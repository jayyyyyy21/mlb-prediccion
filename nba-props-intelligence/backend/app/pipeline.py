"""Pipeline de la jornada: actualizar datos, recalcular, versionar, bloquear y calificar predicciones."""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from .config import settings
from .db import Game, InjuryEntry, JobRun, Player, PlayerGame, Prediction, PredictionChange, SessionLocal, Team, utcnow
from .engine.analyze import PlayerContext, analyze_player
from .engine.calibration import Calibrator
from .engine.features import add_synthetic_games, build_features, load_frames
from .engine.models import EngineModels, fit_engine
from .engine.simulate import STAT_LABELS, prepare
from .ingest import EXCLUDED_STATUSES, ingest_game, refresh_injuries, sync_schedule, sync_teams, today_et
from .sources import espn

log = logging.getLogger(__name__)
MODEL_VERSION = "npi-1.0"

# ---------------------------------------------------------------- inmutabilidad
LOCK_EXEMPT = {"actual", "hit", "graded_at", "void_reason"}


@event.listens_for(Session, "before_flush")
def _guard_predictions(session, flush_context, instances):  # pragma: no cover - probado en tests
    now = utcnow()
    for obj in session.dirty:
        if not isinstance(obj, Prediction):
            continue
        from sqlalchemy import inspect as sa_inspect

        st = sa_inspect(obj)
        changed = {a.key for a in st.attrs if a.history.has_changes()}
        if not changed:
            continue
        start = obj.game_start if obj.game_start.tzinfo else obj.game_start.replace(tzinfo=timezone.utc)
        if changed - LOCK_EXEMPT - {"superseded"}:
            raise PermissionError("Las predicciones son inmutables: cree una nueva versión en lugar de modificarla")
        if "superseded" in changed and start <= now:
            raise PermissionError("La predicción está bloqueada: el partido ya comenzó")
    for obj in session.deleted:
        if isinstance(obj, Prediction):
            raise PermissionError("Las predicciones emitidas no se eliminan")


def _hash(d: dict) -> str:
    return hashlib.sha256(json.dumps(d, sort_keys=True, default=str).encode()).hexdigest()


# ---------------------------------------------------------------- utilidades
def _injury_map() -> dict[str, InjuryEntry]:
    with SessionLocal() as s:
        rows = s.scalars(select(InjuryEntry).where(InjuryEntry.is_current.is_(True))).all()
    return {r.player_id: r for r in rows}


def _team_abbr() -> dict[str, str]:
    with SessionLocal() as s:
        return {t.id: t.abbr for t in s.scalars(select(Team))}


def _roster(team_id: str, F: pd.DataFrame) -> list[dict]:
    try:
        ath = espn.roster(team_id)
        return [
            {"player_id": a["id"], "name": a.get("displayName"), "position": (a.get("position") or {}).get("abbreviation"),
             "roster_status": (a.get("status") or {}).get("name", "Active")}
            for a in ath
        ]
    except Exception as e:  # fuente caída: usar el último equipo conocido en el histórico
        log.warning("roster %s no disponible (%s); se usa el histórico", team_id, e)
        last = F[~F["synthetic"].astype(bool)].sort_values("start_time").groupby("player_id").tail(1)
        last = last[(last["team_id"] == team_id) & (last["start_time"] > last["start_time"].max() - pd.Timedelta(days=30))]
        return [{"player_id": r.player_id, "name": None, "position": r.position, "roster_status": "Active"} for r in last.itertuples()]


# ---------------------------------------------------------------- jornada
def run_day(day: date | None = None, reason: str = "Actualización programada", n_sims: int | None = None) -> dict:
    day = day or today_et()
    job = JobRun(job="run_day")
    with SessionLocal() as s:
        s.add(job)
        s.commit()
        job_id = job.id
    try:
        summary = _run_day(day, reason, n_sims)
        ok, msg = True, json.dumps(summary)
    except Exception as e:
        log.exception("run_day falló")
        ok, msg, summary = False, str(e), {"error": str(e)}
    with SessionLocal() as s:
        j = s.get(JobRun, job_id)
        j.finished_at, j.ok, j.message = utcnow(), ok, msg[:4000]
        s.commit()
    return summary


def refresh_results(days_back: int = 3) -> dict:
    today = today_et()
    ing = 0
    for d in range(days_back, -1, -1):
        day = today - timedelta(days=d)
        try:
            ids = sync_schedule(day)
        except Exception as e:
            log.warning("calendario %s: %s", day, e)
            continue
        with SessionLocal() as s:
            pend = s.scalars(select(Game.id).where(Game.id.in_(ids), Game.status == "STATUS_FINAL",
                                                   Game.boxscore_ingested.is_(False))).all()
        for gid in pend:
            try:
                ing += int(ingest_game(gid))
            except Exception as e:
                log.warning("boxscore %s: %s", gid, e)
    graded = grade_predictions()
    return {"ingested": ing, "graded": graded}


def _run_day(day: date, reason: str, n_sims: int | None) -> dict:
    with SessionLocal() as s:
        if not s.scalar(select(Team.id).limit(1)):
            sync_teams()
    res = refresh_results()
    sync_schedule(day)
    n_inj = refresh_injuries()
    inj = _injury_map()
    now = utcnow()
    with SessionLocal() as s:
        games = s.scalars(select(Game).where(Game.local_date == day.isoformat(), Game.season_type.in_([2, 3, 5]))).all()
    upcoming = [g for g in games if (g.start_time if g.start_time.tzinfo else g.start_time.replace(tzinfo=timezone.utc)) > now
                and g.status == "STATUS_SCHEDULED"]
    if not upcoming:
        return {"day": day.isoformat(), "games": len(games), "upcoming": 0, **res, "injuries": n_inj}
    season = max(g.season for g in upcoming)
    fr = load_frames([season - 1, season])
    fr.pg = fr.pg[fr.pg["season_type"].isin([2, 3])]

    # Plantillas y disponibilidad
    games_in, games_out, evaluate, excluded = [], [], [], []
    names = {}
    for g in upcoming:
        players_in, players_out = [], []
        for tid in (g.home_id, g.away_id):
            for p in _roster(tid, fr.pg):
                pid = p["player_id"]
                names[pid] = p.get("name")
                ie = inj.get(pid)
                status = (ie.status if ie else "Active")
                st_low = status.lower()
                roster_bad = str(p.get("roster_status", "Active")).lower() not in ("active",)
                certain_out = st_low in ("out", "doubtful", "suspension", "suspended", "inactive") or roster_bad
                uncertain = (not certain_out) and st_low in EXCLUDED_STATUSES
                base = {"player_id": pid, "team_id": tid, "position": p.get("position")}
                players_in.append({**base, "absent": certain_out, "play_prob": 0.0 if certain_out else 1.0})
                players_out.append({**base, "absent": certain_out or uncertain, "play_prob": 0.0 if (certain_out or uncertain) else 1.0})
                if certain_out or uncertain:
                    excluded.append({"game": g, "player_id": pid, "team_id": tid, "status": status,
                                     "comment": ie.short_comment if ie else f"Estado en plantilla: {p.get('roster_status')}"})
                else:
                    evaluate.append({"game": g, "player_id": pid, "team_id": tid, "position": p.get("position")})
        common = dict(game_id=g.id, start_time=pd.Timestamp(g.start_time).tz_convert("UTC") if pd.Timestamp(g.start_time).tzinfo else pd.Timestamp(g.start_time, tz="UTC"),
                      local_date=g.local_date, home_id=g.home_id, away_id=g.away_id, season=g.season)
        games_in.append({**common, "players": players_in})
        games_out.append({**common, "players": players_out})

    F_in = build_features(add_synthetic_games(fr, games_in))
    any_uncertain = any(e["status"].lower() in EXCLUDED_STATUSES and e["status"].lower() not in ("out", "doubtful") for e in excluded)
    F_out = build_features(add_synthetic_games(fr, games_out)) if any_uncertain else None

    # Modelos: reentrenar si el último entrenamiento no incluye los partidos de ayer
    E = EngineModels.load()
    cutoff = pd.Timestamp(now)
    if E is None or E.trained_through < (day - timedelta(days=0)).isoformat():
        E = fit_engine(F_in, cutoff, label=day.isoformat())
        E.save()
    cal = Calibrator.load()

    real = F_in[~F_in["synthetic"].astype(bool) & F_in["played"]].sort_values("start_time")
    syn_in = F_in[F_in["synthetic"].astype(bool)].set_index(["game_id", "player_id"])
    syn_out = F_out[F_out["synthetic"].astype(bool)].set_index(["game_id", "player_id"]) if F_out is not None else None

    unc_by_team: dict[str, list[str]] = {}
    out_by_team: dict[str, list[str]] = {}
    for e in excluded:
        lst = out_by_team if e["status"].lower() in ("out", "doubtful", "suspension", "suspended", "inactive") else unc_by_team
        lst.setdefault(e["team_id"], []).append(names.get(e["player_id"]) or e["player_id"])

    keys_eval = [(e["game"].id, e["player_id"]) for e in evaluate if (e["game"].id, e["player_id"]) in syn_in.index]
    rows_in = syn_in.loc[keys_eval].reset_index()
    P_in = prepare(E, rows_in)
    P_out, idx_out = None, {}
    if syn_out is not None:
        rows_out = syn_out.loc[keys_eval].reset_index()
        P_out = prepare(E, rows_out)
        idx_out = {(r.game_id, r.player_id): i for i, r in enumerate(rows_out.itertuples())}

    inj_age = None
    if inj:
        fetched = max(r.fetched_at for r in inj.values())
        fetched = fetched if fetched.tzinfo else fetched.replace(tzinfo=timezone.utc)
        inj_age = (now - fetched).total_seconds() / 3600

    new_preds: list[dict] = []
    abbr = _team_abbr()
    for i, r in enumerate(P_in.rows.itertuples()):
        g = next(e["game"] for e in evaluate if e["game"].id == r.game_id and e["player_id"] == r.player_id)
        hist = real[real["player_id"] == r.player_id]
        pname = names.get(r.player_id) or r.player_id
        home = r.team_id == g.home_id
        opp = g.away_id if home else g.home_id
        base = dict(game=g, player_id=r.player_id, player_name=pname, team_id=r.team_id, opp_id=opp, home=home)
        season_games = int((hist["season"] == g.season).sum())
        if len(hist) < settings.min_games_sample or season_games < 3:
            new_preds.append({**base, "stat": "*", "threshold": 0, "status": "discarded",
                              "reason": "Información insuficiente para generar una predicción confiable "
                                        f"({season_games} partidos esta temporada, {len(hist)} en total)."})
            continue
        ctx = PlayerContext(
            player_id=r.player_id, name=pname, team_id=r.team_id, opp_id=opp, home=home, position=r.position,
            history=hist, season=g.season, uncertain_teammates=unc_by_team.get(r.team_id, []),
            absent_teammates=out_by_team.get(r.team_id, []), injury_age_hours=inj_age,
        )
        j = idx_out.get((r.game_id, r.player_id)) if unc_by_team.get(r.team_id) else None
        ar = analyze_player(E, cal, P_in, i, ctx, P_out if j is not None else None, j, n_sims=n_sims,
                             seed=settings.random_seed + int(r.player_id) % 100000)
        pm = ar["player"]["projected_minutes"]
        if pm < settings.min_projected_minutes:
            new_preds.append({**base, "stat": "*", "threshold": 0, "status": "discarded", "player": ar["player"],
                              "reason": f"Minutos proyectados insuficientes ({pm:.1f} min): participación demasiado incierta."})
            continue
        for pr in ar["props"]:
            new_preds.append({**base, "stat": pr["stat"], "threshold": pr["threshold"], "status": "published",
                              "prop": pr, "player": ar["player"]})
        for d in ar["discarded"]:
            new_preds.append({**base, "stat": d["stat"], "threshold": d["threshold"], "status": "discarded",
                              "reason": d["reason"], "player": ar["player"],
                              "prop": {"probability": d["probability"], "probability_without_context": d["probability_without_context"]}})
    for e in excluded:
        g = e["game"]
        home = e["team_id"] == g.home_id
        new_preds.append({"game": g, "player_id": e["player_id"], "player_name": names.get(e["player_id"]) or e["player_id"],
                          "team_id": e["team_id"], "opp_id": g.away_id if home else g.home_id, "home": home,
                          "stat": "*", "threshold": 0, "status": "discarded",
                          "reason": f"Excluido por disponibilidad: {e['status']}. {e['comment'] or ''}".strip()})

    context = {"injury_snapshot": sorted(f"{k}:{v.status}" for k, v in inj.items()),
               "absent": out_by_team, "uncertain": unc_by_team}
    stats = persist(new_preds, reason, context, n_sims or settings.n_sims)
    return {"day": day.isoformat(), "games": len(games), "upcoming": len(upcoming), "evaluated": len(P_in.rows),
            "excluded": len(excluded), **stats, **res, "injuries": n_inj, "model_trained_through": E.trained_through,
            "calibration_through": cal.through}


# ---------------------------------------------------------------- persistencia y versiones
def _change_reason(prev_ctx: dict | None, ctx: dict, team_id: str, default: str) -> str:
    if not prev_ctx:
        return default
    msgs = []
    for kind, label in (("absent", "baja confirmada"), ("uncertain", "en duda")):
        a = set(prev_ctx.get(kind, {}).get(team_id, []))
        b = set(ctx.get(kind, {}).get(team_id, []))
        for n in sorted(b - a):
            msgs.append(f"{n}: {label}")
        for n in sorted(a - b):
            msgs.append(f"{n}: deja de figurar como {label}")
    if msgs:
        return "Cambio en el reporte de lesiones de su equipo — " + "; ".join(msgs)
    return default


def persist(preds: list[dict], reason: str, context: dict, n_sims: int) -> dict:
    now = utcnow()
    created = updated = unchanged = withdrawn = locked = 0
    with SessionLocal() as s:
        game_ids = {p["game"].id for p in preds}
        current = s.scalars(select(Prediction).where(Prediction.game_id.in_(game_ids), Prediction.superseded.is_(False))).all()
        cur_by_key = {c.key: c for c in current}
        seen = set()
        for p in preds:
            g = p["game"]
            start = g.start_time if g.start_time.tzinfo else g.start_time.replace(tzinfo=timezone.utc)
            key = f"{g.id}:{p['player_id']}:{p['stat']}:{p['threshold']:g}"
            seen.add(key)
            if start <= now:
                locked += 1
                continue
            prop = p.get("prop") or {}
            player = p.get("player") or {}
            prob = float(prop.get("probability", 0.0))
            details = {"prop": prop, "player": player, "reason": p.get("reason"), "context": context,
                       "sources": _sources(g.id, p["player_id"])}
            prev = cur_by_key.get(key)
            if prev is not None:
                same_status = prev.status == p["status"]
                prev_prop = (prev.details or {}).get("prop") or {}
                same_method = (prev.n_sims == n_sims and prev.model_version == MODEL_VERSION
                               and prev_prop.get("calibrated") == prop.get("calibrated"))
                if same_status and same_method and abs(prev.probability - prob) < 0.01:
                    unchanged += 1
                    continue
                why = _change_reason((prev.details or {}).get("context"), context, p["team_id"], reason)
                if not same_method and abs(prev.probability - prob) < 0.01 and why == reason:
                    why = f"{reason}: recálculo con {n_sims:,} simulaciones" + (" y calibración actualizada" if prop.get("calibrated") else "")
                s.add(PredictionChange(
                    key=key, game_id=g.id, local_date=g.local_date, player_name=p["player_name"], stat=p["stat"],
                    threshold=p["threshold"], old_probability=prev.probability, new_probability=prob,
                    old_status=prev.status, new_status=p["status"], reason=why, changed_at=now,
                ))
                prev.superseded = True
                version = prev.version + 1
                updated += 1
            else:
                version = 1
                created += 1
            payload = {"key": key, "version": version, "probability": prob, "status": p["status"], "details": details}
            s.add(Prediction(
                key=key, version=version, superseded=False, game_id=g.id, local_date=g.local_date,
                player_id=p["player_id"], player_name=p["player_name"], team_id=p["team_id"], opp_id=p["opp_id"],
                home=p["home"], stat=p["stat"], threshold=float(p["threshold"]), probability=prob,
                probability_raw=float(prop.get("probability_raw", prob)), projection=float(prop.get("projection", 0.0)),
                projection_median=float(prop.get("median", 0.0)), projected_minutes=float(player.get("projected_minutes", 0.0)),
                tier=prop.get("tier", "Descartada") if p["status"] == "published" else "Descartada",
                risk_level=prop.get("risk_level", "—"), data_quality=float((player.get("data_quality") or {}).get("score", 0.0)),
                consistency=float(prop.get("consistency", 0.0)), hit_rate_l10=(prop.get("hits") or {}).get("l10"),
                status=p["status"], discard_reason=p.get("reason"), details=details, n_sims=n_sims,
                model_version=MODEL_VERSION, payload_hash=_hash(payload), created_at=now, game_start=start,
            ))
        # predicciones vigentes que ya no se generan (p. ej. umbral que dejó de cumplir el mínimo)
        for key, c in cur_by_key.items():
            if key in seen:
                continue
            start = c.game_start if c.game_start.tzinfo else c.game_start.replace(tzinfo=timezone.utc)
            if start <= now:
                continue
            c.superseded = True
            s.add(PredictionChange(
                key=key, game_id=c.game_id, local_date=c.local_date, player_name=c.player_name, stat=c.stat,
                threshold=c.threshold, old_probability=c.probability, new_probability=None, old_status=c.status,
                new_status="retirada", reason=_change_reason((c.details or {}).get("context"), context, c.team_id, reason)
                + " (la predicción ya no cumple los criterios de publicación)", changed_at=now,
            ))
            withdrawn += 1
        s.commit()
    return {"created": created, "updated": updated, "unchanged": unchanged, "withdrawn": withdrawn, "locked": locked}


def _sources(game_id: str, player_id: str) -> list[dict]:
    now = utcnow().isoformat()
    return [
        {"name": "ESPN — boxscores y jugada a jugada (temporadas 2025-26 y 2026-27)", "url": espn.player_link(player_id), "updated": now},
        {"name": "ESPN — partido", "url": espn.game_link(game_id), "updated": now},
        {"name": "ESPN — reporte de lesiones", "url": espn.INJURY_SOURCE_LINK, "updated": now},
        {"name": "NBA — reporte oficial de lesiones (referencia)", "url": espn.NBA_OFFICIAL_INJURY_LINK, "updated": None},
    ]


# ---------------------------------------------------------------- calificación
def grade_predictions() -> int:
    from .engine.analyze import stat_value

    n = 0
    with SessionLocal() as s:
        pend = s.scalars(select(Prediction).where(Prediction.graded_at.is_(None), Prediction.stat != "*")).all()
        if not pend:
            return 0
        gids = {p.game_id for p in pend}
        games = {g.id: g for g in s.scalars(select(Game).where(Game.id.in_(gids)))}
        for p in pend:
            g = games.get(p.game_id)
            if g is None or g.status != "STATUS_FINAL" or not g.boxscore_ingested:
                if g is not None and g.status in ("STATUS_POSTPONED", "STATUS_CANCELED"):
                    p.void_reason = "Partido aplazado/cancelado"
                    p.graded_at = utcnow()
                continue
            pg = s.scalars(select(PlayerGame).where(PlayerGame.game_id == p.game_id, PlayerGame.player_id == p.player_id)).first()
            p.graded_at = utcnow()
            if pg is None or pg.dnp or pg.minutes <= 0:
                p.void_reason = "No jugó"
                continue
            df = pd.DataFrame([{c: getattr(pg, c) for c in ("pts", "tpm", "oreb", "dreb", "ast", "stl", "blk")}])
            val = float(stat_value(df, p.stat).iloc[0])
            p.actual = val
            p.hit = bool(val >= p.threshold)
            n += 1
        s.commit()
    return n
