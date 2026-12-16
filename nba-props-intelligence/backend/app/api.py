"""API REST (FastAPI) de NBA PROPS INTELLIGENCE."""
from __future__ import annotations

import logging
import os
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, or_, select, text

from .config import settings
from .db import (
    Game, InjuryEntry, JobRun, ModelSelection, Player, PlayerGame, Prediction, PredictionChange, SessionLocal,
    ShotProfile, SourceStatus, Team, TeamGame, engine, init_db, utcnow,
)
from .engine.analyze import stat_value
from .engine.calibration import Calibrator
from .engine.models import EngineModels, feature_label
from .engine.simulate import ALL_STATS, STAT_LABELS
from .ingest import today_et
from .metrics import backtest_performance, live_performance

log = logging.getLogger(__name__)
app = FastAPI(title="NBA PROPS INTELLIGENCE", version="1.0",
              description="Predicciones estadísticas individuales de la NBA sin cuotas ni líneas de apuestas.")
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"])

UNAVAILABLE = [
    {"name": "Synergy Sports (tipos de jugada oficiales)", "status": "No disponible",
     "detail": "Requiere acceso autorizado. Se usan aproximaciones de tipo de jugada derivadas de la jugada a jugada de ESPN."},
    {"name": "NBA.com Stats (tracking: toques, posesión, asistencias potenciales, oportunidades de rebote)", "status": "No disponible",
     "detail": "stats.nba.com / cdn.nba.com rechazan las peticiones desde este servidor. Estas métricas no se usan ni se inventan."},
    {"name": "Cleaning the Glass", "status": "No disponible", "detail": "Requiere suscripción; no integrado."},
    {"name": "PBP Stats / Dunks and Threes / Basketball Reference", "status": "No integrado",
     "detail": "Sin API autorizada integrada. Basketball Reference se enlaza como referencia, no se extraen datos."},
    {"name": "Defensor asignado y dobles marcajes", "status": "No disponible",
     "detail": "Requiere datos de tracking/matchups; el riesgo se indica como no evaluable."},
]


@app.on_event("startup")
def _startup():
    init_db()
    if os.environ.get("ENABLE_SCHEDULER", "0") == "1":
        from .scheduler import start_scheduler

        start_scheduler()


def _team_map() -> dict[str, dict]:
    with SessionLocal() as s:
        return {t.id: {"id": t.id, "abbr": t.abbr, "name": t.name, "logo": t.logo, "color": t.color} for t in s.scalars(select(Team))}


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def require_admin(x_admin_token: str | None = Header(default=None)):
    if not settings.admin_token or x_admin_token != settings.admin_token:
        raise HTTPException(status_code=401, detail="Token de administración inválido o no configurado")


# ------------------------------------------------------------------------------------------------ estado
@app.get("/api/health")
def health():
    return {"ok": True, "time": utcnow().isoformat()}


@app.get("/api/status")
def status():
    E = EngineModels.load()
    cal = Calibrator.load()
    with SessionLocal() as s:
        sources = [
            {"name": r.name, "url": r.url, "available": r.available, "last_success": _iso(r.last_success),
             "last_attempt": _iso(r.last_attempt), "message": r.message}
            for r in s.scalars(select(SourceStatus))
        ]
        jobs = [
            {"job": j.job, "started_at": _iso(j.started_at), "finished_at": _iso(j.finished_at), "ok": j.ok, "message": j.message}
            for j in s.scalars(select(JobRun).order_by(JobRun.id.desc()).limit(10))
        ]
        last_game = s.scalar(select(func.max(Game.start_time)).where(Game.boxscore_ingested.is_(True)))
        n_games = s.scalar(select(func.count()).select_from(Game).where(Game.boxscore_ingested.is_(True)))
        inj_time = s.scalar(select(func.max(InjuryEntry.fetched_at)))
    model = None
    if E is not None:
        model = {
            "trained_through": E.trained_through, "n_train": E.meta.get("n_train"),
            "train_period": [E.meta.get("first"), E.meta.get("last")],
            "stats": {
                st: {"chosen": m.chosen, "scores": m.scores, "dispersion_r": round(m.dispersion, 2), "halflife_games": m.halflife,
                     "prior_minutes": m.prior_k,
                     "coefficients": [{"feature": k, "label": feature_label(st, k), "coef": round(v, 4)}
                                      for k, v in m.coefficients.items() if not k.startswith("_")]}
                for st, m in E.stats.items()
            },
            "minutes": {"chosen": E.minutes.chosen, "scores": E.minutes.scores},
            "margin": {"slope": round(E.margin.slope, 3), "home_advantage": round(E.margin.hca, 2), "sd": round(E.margin.sd, 2),
                       "p_ot_close": round(E.margin.p_ot_close, 3)},
            "correlation": {"stats": list(E.stats), "matrix": np.round(E.corr, 3).tolist()},
        }
    return {
        "sources": sources, "unavailable_sources": UNAVAILABLE, "jobs": jobs, "model": model,
        "calibration": {"through": cal.through, "stats": sorted(cal.maps)},
        "data": {"games_ingested": n_games, "last_game": _iso(last_game), "injuries_fetched_at": _iso(inj_time)},
        "settings": {"n_sims": settings.n_sims, "min_probability": settings.min_probability,
                     "max_probability": settings.max_probability, "min_games_sample": settings.min_games_sample,
                     "min_projected_minutes": settings.min_projected_minutes},
    }


# ------------------------------------------------------------------------------------------------ partidos
def _game_dict(g: Game, teams: dict) -> dict:
    return {
        "id": g.id, "date": g.local_date, "start_time": _iso(g.start_time), "status": g.status,
        "home": teams.get(g.home_id, {"id": g.home_id}), "away": teams.get(g.away_id, {"id": g.away_id}),
        "home_score": g.home_score, "away_score": g.away_score, "venue": g.venue,
        "link": f"https://www.espn.com/nba/game/_/gameId/{g.id}",
    }


@app.get("/api/games")
def games(day: str | None = Query(default=None, alias="date")):
    d = day or today_et().isoformat()
    teams = _team_map()
    with SessionLocal() as s:
        gs = s.scalars(select(Game).where(Game.local_date == d).order_by(Game.start_time)).all()
        counts = dict(s.execute(
            select(Prediction.game_id, func.count()).where(Prediction.local_date == d, Prediction.status == "published",
                                                           Prediction.superseded.is_(False)).group_by(Prediction.game_id)
        ).all())
    return {"date": d, "games": [{**_game_dict(g, teams), "n_props": counts.get(g.id, 0)} for g in gs]}


@app.get("/api/schedule")
def schedule(start: str | None = None, days: int = 14):
    s0 = date.fromisoformat(start) if start else today_et() - timedelta(days=3)
    s1 = s0 + timedelta(days=days)
    teams = _team_map()
    with SessionLocal() as s:
        gs = s.scalars(select(Game).where(Game.local_date >= s0.isoformat(), Game.local_date <= s1.isoformat())
                       .order_by(Game.start_time)).all()
    out: dict[str, list] = {}
    for g in gs:
        out.setdefault(g.local_date, []).append(_game_dict(g, teams))
    return {"start": s0.isoformat(), "end": s1.isoformat(), "days": out,
            "note": "El calendario se sincroniza con ESPN durante la actualización diaria."}


@app.get("/api/games/{game_id}")
def game_detail(game_id: str):
    teams = _team_map()
    with SessionLocal() as s:
        g = s.get(Game, game_id)
        if g is None:
            raise HTTPException(404, "Partido no encontrado")
    preds = predictions(game=game_id, date_=g.local_date, status="all", dedupe=False, limit=1000)
    return {"game": _game_dict(g, teams), "predictions": preds["items"], "team_profiles": {
        g.home_id: team_profile(g.home_id), g.away_id: team_profile(g.away_id)}}


# ------------------------------------------------------------------------------------------------ predicciones
def _pred_dict(p: Prediction, teams: dict, full: bool = False) -> dict:
    d = {
        "id": p.id, "key": p.key, "version": p.version, "game_id": p.game_id, "date": p.local_date,
        "player_id": p.player_id, "player_name": p.player_name, "team": teams.get(p.team_id, {"id": p.team_id}),
        "opponent": teams.get(p.opp_id, {"id": p.opp_id}), "home": p.home, "stat": p.stat,
        "stat_label": STAT_LABELS.get(p.stat, "Jugador"), "threshold": p.threshold, "probability": p.probability,
        "projection": p.projection, "median": p.projection_median, "projected_minutes": p.projected_minutes,
        "tier": p.tier, "risk_level": p.risk_level, "data_quality": p.data_quality, "consistency": p.consistency,
        "hit_rate_l10": p.hit_rate_l10, "status": p.status, "discard_reason": p.discard_reason,
        "created_at": _iso(p.created_at), "game_start": _iso(p.game_start),
        "locked": (p.game_start if p.game_start.tzinfo else p.game_start.replace(tzinfo=timezone.utc)) <= utcnow(),
        "actual": p.actual, "hit": p.hit, "void_reason": p.void_reason, "n_sims": p.n_sims, "model_version": p.model_version,
        "payload_hash": p.payload_hash,
    }
    det = p.details or {}
    prop = det.get("prop") or {}
    d["label"] = prop.get("label") or (f"{p.threshold:g}+ {STAT_LABELS.get(p.stat, '')}" if p.stat != "*" else "Jugador descartado")
    d["headshot"] = None
    if full:
        d["details"] = det
    else:
        d["favorable"] = (prop.get("favorable") or [])[:4]
        d["risks"] = (prop.get("risks") or [])[:5]
        d["hits"] = prop.get("hits")
        d["probability_without_context"] = prop.get("probability_without_context")
        d["calibrated"] = prop.get("calibrated")
        d["data_quality_label"] = ((det.get("player") or {}).get("data_quality") or {}).get("label")
    return d


@app.get("/api/predictions")
def predictions_endpoint(
    date_: str | None = Query(default=None, alias="date"),
    min_prob: float = 0.0, max_prob: float = 1.0, player: str | None = None, team: str | None = None,
    game: str | None = None, stat: str | None = None, min_threshold: float | None = None, max_threshold: float | None = None,
    venue: str | None = Query(default=None, description="home | away"), risk: str | None = Query(default=None, description="Bajo,Medio,Alto"),
    min_minutes: float | None = None, min_quality: float | None = None, min_consistency: float | None = None,
    sort: str = Query(default="probability", description="probability | consistency | quality | relevance | risk"),
    dedupe: bool = True, status: str = "published", limit: int = 500,
    dedupe_by: str = Query(default="threshold", description="threshold (umbral más exigente) | probability (más probable)"),
):
    return predictions(date_, min_prob, max_prob, player, team, game, stat, min_threshold, max_threshold, venue, risk,
                       min_minutes, min_quality, min_consistency, sort, dedupe, status, limit, dedupe_by)


def predictions(
    date_: str | None = None, min_prob: float = 0.0, max_prob: float = 1.0, player: str | None = None,
    team: str | None = None, game: str | None = None, stat: str | None = None, min_threshold: float | None = None,
    max_threshold: float | None = None, venue: str | None = None, risk: str | None = None,
    min_minutes: float | None = None, min_quality: float | None = None, min_consistency: float | None = None,
    sort: str = "probability", dedupe: bool = True, status: str = "published", limit: int = 500,
    dedupe_by: str = "threshold",
):
    teams = _team_map()
    q = select(Prediction).where(Prediction.superseded.is_(False))
    if date_ or not game:
        q = q.where(Prediction.local_date == (date_ or today_et().isoformat()))
    if status != "all":
        q = q.where(Prediction.status == status)
    if game:
        q = q.where(Prediction.game_id == game)
    if player:
        q = q.where(or_(Prediction.player_name.ilike(f"%{player}%"), Prediction.player_id == player))
    if team:
        tid = next((k for k, v in teams.items() if v["abbr"].lower() == team.lower() or k == team), team)
        q = q.where(Prediction.team_id == tid)
    if stat:
        q = q.where(Prediction.stat.in_(stat.split(",")))
    if status == "published":
        q = q.where(Prediction.probability >= min_prob, Prediction.probability <= max_prob)
    if min_threshold is not None:
        q = q.where(Prediction.threshold >= min_threshold)
    if max_threshold is not None:
        q = q.where(Prediction.threshold <= max_threshold)
    if venue in ("home", "away"):
        q = q.where(Prediction.home.is_(venue == "home"))
    if risk:
        q = q.where(Prediction.risk_level.in_(risk.split(",")))
    if min_minutes is not None:
        q = q.where(Prediction.projected_minutes >= min_minutes)
    if min_quality is not None:
        q = q.where(Prediction.data_quality >= min_quality)
    if min_consistency is not None:
        q = q.where(Prediction.consistency >= min_consistency)
    with SessionLocal() as s:
        rows = s.scalars(q).all()
    if dedupe and status == "published":
        best: dict[tuple, Prediction] = {}
        for p in rows:  # un único umbral por jugador y estadística (el más exigente o el más probable)
            k = (p.game_id, p.player_id, p.stat)
            better = p.probability > best[k].probability if (k in best and dedupe_by == "probability") else (
                k in best and p.threshold > best[k].threshold)
            if k not in best or better:
                best[k] = p
        rows = list(best.values())
    risk_ord = {"Bajo": 0, "Medio": 1, "Alto": 2}
    keyf = {
        "probability": lambda p: (-p.probability, -p.data_quality),
        "consistency": lambda p: (-p.consistency, -p.probability),
        "quality": lambda p: (-p.data_quality, -p.probability),
        "relevance": lambda p: (-(p.probability * min(1.0, p.threshold / max(p.projection, 1e-6))), -p.probability),
        "risk": lambda p: (risk_ord.get(p.risk_level, 3), -p.probability),
    }.get(sort, lambda p: -p.probability)
    rows.sort(key=keyf)
    return {"count": len(rows), "items": [_pred_dict(p, teams) for p in rows[:limit]]}


@app.get("/api/predictions/{pred_id}")
def prediction_detail(pred_id: int):
    teams = _team_map()
    with SessionLocal() as s:
        p = s.get(Prediction, pred_id)
        if p is None:
            raise HTTPException(404, "Predicción no encontrada")
        versions = s.scalars(select(Prediction).where(Prediction.key == p.key).order_by(Prediction.version)).all()
        changes = s.scalars(select(PredictionChange).where(PredictionChange.key == p.key).order_by(PredictionChange.changed_at)).all()
    d = _pred_dict(p, teams, full=True)
    d["versions"] = [{"id": v.id, "version": v.version, "probability": v.probability, "status": v.status,
                      "created_at": _iso(v.created_at), "superseded": v.superseded} for v in versions]
    d["changes"] = [_change_dict(c) for c in changes]
    return d


@app.get("/api/rankings")
def rankings(date_: str | None = Query(default=None, alias="date")):
    d = date_ or today_et().isoformat()
    allp = predictions(date_=d, dedupe=True, limit=5000, dedupe_by="probability")["items"]
    def top(items, n=10):
        return items[:n]
    by = lambda st: [p for p in allp if p["stat"] in st]
    low_risk = sorted([p for p in allp if p["risk_level"] == "Bajo"], key=lambda p: -p["probability"])
    disc = predictions(date_=d, status="discarded", dedupe=False, limit=5000)["items"]
    return {
        "date": d,
        "top_general": top(_diverse(allp)),
        "points": top(by({"pts"})), "rebounds": top(by({"reb", "oreb", "dreb"})), "assists": top(by({"ast"})),
        "blocks": top(by({"blk"})), "steals": top(by({"stl"})), "threes": top(by({"tpm"})),
        "combined": top(by({"pra", "pr", "pa", "ra", "dd", "td"})), "low_risk": top(low_risk),
        "discarded": disc,
    }


def _diverse(items: list[dict], per_player: int = 2) -> list[dict]:
    """Top general sin saturar con el mismo jugador."""
    seen: dict[str, int] = {}
    out = []
    for p in items:
        c = seen.get(p["player_id"], 0)
        if c >= per_player:
            continue
        seen[p["player_id"]] = c + 1
        out.append(p)
    return out


def _change_dict(c: PredictionChange) -> dict:
    return {"key": c.key, "game_id": c.game_id, "date": c.local_date, "player_name": c.player_name, "stat": c.stat,
            "stat_label": STAT_LABELS.get(c.stat, "Jugador"), "threshold": c.threshold, "old_probability": c.old_probability,
            "new_probability": c.new_probability, "old_status": c.old_status, "new_status": c.new_status,
            "reason": c.reason, "changed_at": _iso(c.changed_at)}


@app.get("/api/changes")
def changes(date_: str | None = Query(default=None, alias="date"), limit: int = 300):
    d = date_ or today_et().isoformat()
    with SessionLocal() as s:
        rows = s.scalars(select(PredictionChange).where(PredictionChange.local_date == d)
                         .order_by(PredictionChange.changed_at.desc()).limit(limit)).all()
    return {"date": d, "items": [_change_dict(c) for c in rows]}


@app.get("/api/history")
def history(start: str | None = None, end: str | None = None, stat: str | None = None, result: str | None = None,
            player: str | None = None, limit: int = 1000):
    teams = _team_map()
    e = end or today_et().isoformat()
    s0 = start or (date.fromisoformat(e) - timedelta(days=30)).isoformat()
    q = select(Prediction).where(Prediction.superseded.is_(False), Prediction.status == "published",
                                 Prediction.local_date >= s0, Prediction.local_date <= e)
    if stat:
        q = q.where(Prediction.stat.in_(stat.split(",")))
    if player:
        q = q.where(Prediction.player_name.ilike(f"%{player}%"))
    if result == "hit":
        q = q.where(Prediction.hit.is_(True))
    elif result == "miss":
        q = q.where(Prediction.hit.is_(False))
    elif result == "pending":
        q = q.where(Prediction.graded_at.is_(None))
    elif result == "void":
        q = q.where(Prediction.void_reason.is_not(None))
    with SessionLocal() as s:
        rows = s.scalars(q.order_by(Prediction.local_date.desc(), Prediction.probability.desc()).limit(limit)).all()
    return {"start": s0, "end": e, "items": [_pred_dict(p, teams) for p in rows]}


@app.get("/api/performance")
def performance():
    return {"live": live_performance(), "backtest": backtest_performance()}


# ------------------------------------------------------------------------------------------------ jugadores
@app.get("/api/players/search")
def player_search(q: str, limit: int = 20):
    teams = _team_map()
    with SessionLocal() as s:
        rows = s.scalars(select(Player).where(Player.name.ilike(f"%{q}%")).order_by(Player.name).limit(limit)).all()
    return {"items": [{"id": p.id, "name": p.name, "position": p.position, "team": teams.get(p.team_id or "", None),
                       "headshot": p.headshot} for p in rows]}


@app.get("/api/players/{player_id}")
def player_detail(player_id: str, games: int = 40):
    teams = _team_map()
    with SessionLocal() as s:
        p = s.get(Player, player_id)
        if p is None:
            raise HTTPException(404, "Jugador no encontrado")
        rows = s.execute(
            select(PlayerGame, Game.local_date, Game.season, Game.season_type).join(Game, Game.id == PlayerGame.game_id)
            .where(PlayerGame.player_id == player_id, Game.season_type.in_([2, 3])).order_by(Game.start_time.desc()).limit(200)
        ).all()
        inj = s.scalars(select(InjuryEntry).where(InjuryEntry.player_id == player_id, InjuryEntry.is_current.is_(True))).first()
        preds = s.scalars(select(Prediction).where(Prediction.player_id == player_id, Prediction.superseded.is_(False))
                          .order_by(Prediction.local_date.desc()).limit(60)).all()
    log_rows = []
    for pg, ld, season, stype in rows:
        log_rows.append({
            "game_id": pg.game_id, "date": ld, "season": season, "opp": teams.get(pg.opp_id, {}).get("abbr"), "home": pg.home,
            "dnp": pg.dnp, "dnp_reason": pg.dnp_reason, "starter": pg.starter, "min": pg.minutes, "pts": pg.pts, "reb": pg.reb,
            "ast": pg.ast, "stl": pg.stl, "blk": pg.blk, "tpm": pg.tpm, "tpa": pg.tpa, "fgm": pg.fgm, "fga": pg.fga,
            "ftm": pg.ftm, "fta": pg.fta, "oreb": pg.oreb, "dreb": pg.dreb, "tov": pg.tov, "pf": pg.pf, "pm": pg.plus_minus,
        })
    df = pd.DataFrame(log_rows)
    summary = {}
    if not df.empty:
        played = df[~df["dnp"]].copy()
        cur = played["season"].max() if not played.empty else None
        for st in ("pts", "reb", "ast", "stl", "blk", "tpm", "oreb", "dreb", "min"):
            v = played[st].astype(float)
            vs = played.loc[played["season"] == cur, st].astype(float)
            summary[st] = {"season": round(vs.mean(), 2) if len(vs) else None, "l5": round(v.head(5).mean(), 2) if len(v) else None,
                           "l10": round(v.head(10).mean(), 2) if len(v) else None, "l20": round(v.head(20).mean(), 2) if len(v) else None,
                           "median": round(vs.median(), 2) if len(vs) else None, "sd": round(vs.std(ddof=1), 2) if len(vs) > 2 else None,
                           "home": round(played.loc[(played["season"] == cur) & played["home"], st].mean(), 2) if len(vs) else None,
                           "away": round(played.loc[(played["season"] == cur) & ~played["home"], st].mean(), 2) if len(vs) else None}
    return {
        "player": {"id": p.id, "name": p.name, "position": p.position, "team": teams.get(p.team_id or ""), "headshot": p.headshot,
                   "link": f"https://www.espn.com/nba/player/_/id/{p.id}"},
        "injury": {"status": inj.status, "comment": inj.short_comment, "reported_at": _iso(inj.reported_at)} if inj else None,
        "summary": summary, "game_log": log_rows[:games],
        "predictions": [_pred_dict(x, teams) for x in preds],
    }


# ------------------------------------------------------------------------------------------------ equipos
_profile_cache: dict[str, tuple[datetime, dict]] = {}


def _season_now() -> int:
    with SessionLocal() as s:
        return int(s.scalar(select(func.max(Game.season)).where(Game.boxscore_ingested.is_(True))) or 0)


def _team_tables(season: int):
    tg = pd.read_sql(text("SELECT tg.* FROM team_games tg JOIN games g ON g.id=tg.game_id WHERE g.season=:s AND g.season_type=2"),
                     engine, params={"s": season})
    sp = pd.read_sql(text("SELECT sp.team_id, sp.opp_id, sp.category, sp.attempts, sp.makes, sp.points, sp.assisted FROM shot_profiles sp "
                          "JOIN games g ON g.id=sp.game_id WHERE g.season=:s AND g.season_type=2"), engine, params={"s": season})
    return tg, sp


@app.get("/api/teams")
def teams_overview():
    season = _season_now()
    tg, sp = _team_tables(season)
    teams = _team_map()
    if tg.empty:
        return {"season": season, "items": []}
    opp = tg[["game_id", "team_id", "pts", "fga", "fgm", "tpa", "tpm", "fta", "oreb", "dreb", "ast", "tov", "stl", "blk"]].rename(
        columns=lambda c: f"o_{c}" if c not in ("game_id",) else c)
    m = tg.merge(opp, on="game_id")
    m = m[m["team_id"] != m["o_team_id"]]
    g = m.groupby("team_id").sum(numeric_only=True)
    n = m.groupby("team_id").size()
    poss = g["possessions"]
    out = []
    for tid in g.index:
        r = g.loc[tid]
        out.append({
            "team": teams.get(tid, {"id": tid}), "games": int(n[tid]),
            "pace": round(r["possessions"] / n[tid] * 48 / (r["minutes"] / n[tid] / 5), 1),
            "ortg": round(r["pts"] / poss[tid] * 100, 1), "drtg": round(r["o_pts"] / poss[tid] * 100, 1),
            "net": round((r["pts"] - r["o_pts"]) / poss[tid] * 100, 1),
            "three_rate": round(r["tpa"] / r["fga"], 3), "ft_rate": round(r["fta"] / r["fga"], 3),
            "oreb_pct": round(r["oreb"] / (r["oreb"] + r["o_dreb"]), 3), "dreb_pct": round(r["dreb"] / (r["dreb"] + r["o_oreb"]), 3),
            "tov_pct": round(r["tov"] / poss[tid], 3), "forced_tov_pct": round(r["o_tov"] / poss[tid], 3),
            "ast_rate": round(r["ast"] / max(r["fgm"], 1), 3), "opp_three_rate": round(r["o_tpa"] / r["o_fga"], 3),
            "blk_per_game": round(r["blk"] / n[tid], 1), "stl_per_game": round(r["stl"] / n[tid], 1),
        })
    out.sort(key=lambda x: -x["net"])
    return {"season": season, "items": out}


@app.get("/api/teams/{team_id}")
def team_profile(team_id: str):
    now = utcnow()
    c = _profile_cache.get(team_id)
    if c and (now - c[0]).total_seconds() < 600:
        return c[1]
    season = _season_now()
    tg, sp = _team_tables(season)
    teams = _team_map()
    ov = next((x for x in teams_overview()["items"] if x["team"]["id"] == team_id), None)
    if sp.empty or ov is None:
        return {"team": teams.get(team_id), "overview": ov, "offense": [], "defense": []}
    lg = sp.groupby("category")[["attempts", "makes", "points"]].sum()
    lg_zone_tot = lg.loc[lg.index.isin(["rim", "paint", "mid", "three_cs", "three_pu"]), "attempts"].sum()
    def prof(df):
        z = df.groupby("category")[["attempts", "makes", "points", "assisted"]].sum()
        tot = z.loc[z.index.isin(["rim", "paint", "mid", "three_cs", "three_pu"]), "attempts"].sum()
        rows = []
        for cat in ["rim", "paint", "mid", "three_cs", "three_pu", "act_drive", "act_cut", "act_post", "act_putback", "act_pullup2"]:
            if cat not in z.index:
                continue
            a, mk, pts = z.loc[cat, ["attempts", "makes", "points"]]
            lga, lgp = lg.loc[cat, "attempts"], lg.loc[cat, "points"]
            rows.append({"category": cat, "label": CATEGORY_LABELS.get(cat, cat), "freq": round(a / max(tot, 1), 3),
                         "league_freq": round(lga / max(lg_zone_tot, 1) * 1, 3),
                         "pps": round(pts / max(a, 1), 3), "league_pps": round(lgp / max(lga, 1), 3), "attempts": int(a)})
        return rows
    data = {
        "team": teams.get(team_id), "season": season, "overview": ov,
        "offense": prof(sp[sp["team_id"] == team_id]),
        "defense": prof(sp[sp["opp_id"] == team_id]),
        "note": "Tipos de jugada aproximados a partir de las descripciones de la jugada a jugada de ESPN "
                "(no son datos oficiales de Synergy). 'freq' = frecuencia sobre tiros de campo; 'pps' = puntos por tiro.",
    }
    _profile_cache[team_id] = (now, data)
    return data


CATEGORY_LABELS = {
    "rim": "Cerca del aro", "paint": "Pintura (no aro)", "mid": "Media distancia", "three_cs": "Triple sin bote (aprox. catch & shoot)",
    "three_pu": "Triple tras bote", "act_drive": "Penetraciones", "act_cut": "Cortes / alley-oop", "act_post": "Juego de poste",
    "act_putback": "Segundas oportunidades (putback)", "act_pullup2": "Tiro de 2 tras bote",
}


@app.get("/api/injuries")
def injuries():
    teams = _team_map()
    with SessionLocal() as s:
        rows = s.scalars(select(InjuryEntry).where(InjuryEntry.is_current.is_(True)).order_by(InjuryEntry.team_id)).all()
    fetched = max((r.fetched_at for r in rows), default=None)
    return {"fetched_at": _iso(fetched), "source": "https://www.espn.com/nba/injuries",
            "official_reference": "https://official.nba.com/",
            "items": [{"player_id": r.player_id, "player_name": r.player_name, "team": teams.get(r.team_id, {"id": r.team_id}),
                       "status": r.status, "comment": r.short_comment, "reported_at": _iso(r.reported_at)} for r in rows]}


# ------------------------------------------------------------------------------------------------ administración
@app.post("/api/admin/run", dependencies=[Depends(require_admin)])
def admin_run(date_: str | None = Query(default=None, alias="date"), n_sims: int | None = None):
    from .pipeline import run_day

    d = date.fromisoformat(date_) if date_ else today_et()
    return run_day(d, reason="Ejecución manual", n_sims=n_sims)


@app.post("/api/admin/refresh-results", dependencies=[Depends(require_admin)])
def admin_refresh():
    from .pipeline import refresh_results

    return refresh_results()
