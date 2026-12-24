"""Pronóstico en vivo de la versión 2 para un partido.

Produce, a partir de lo que ya calculó el motor original (variables, QB
esperado, lesiones), las piezas nuevas:
* probabilidad deportiva (modelo v2 + simulación por posesiones con escenarios
  de disponibilidad de jugadores en duda),
* probabilidad de mercado sin margen y probabilidad final combinada,
* índice de vulnerabilidad del favorito y detector de sorpresas,
* análisis del agente crítico, nivel de incertidumbre, calidad de los datos y fuentes.
"""
from __future__ import annotations

import itertools
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from . import db, ensemble, v2model, weather_effect
from .critic import critique
from .pregame import INJ_LABELS, injury_features, unit_of
from .simulate import simulate_v2
from .v2features import MatchupCache, UPSET_SIGNALS

# Antigüedad máxima (horas) antes de marcar una fuente como desactualizada.
STALE_HOURS = {"nflverse_schedules": 30, "nfl_injury_report": 30, "espn_injuries": 12, "espn_depth_chart": 30,
               "market_snapshots": 12, "nflverse_lines": 30}
SOURCES = [
    {"name": "nflverse (calendario, play-by-play, reportes de lesiones, snaps, líneas de consenso)",
     "url": "https://github.com/nflverse/nflverse-data"},
    {"name": "ESPN (estado de lesiones, depth chart, líneas de DraftKings)", "url": "https://www.espn.com/nfl/"},
    {"name": "Open-Meteo / weather.gov / MET Norway (clima)", "url": "https://open-meteo.com"},
    {"name": "The Odds API (varias casas; opcional con clave)", "url": "https://the-odds-api.com"},
]


def availability_p_miss(category: str, position: str | None, avail: dict) -> float:
    unit = unit_of(position)
    if category in ("confirmada", "simulada"):
        return 1.0
    if category == "probable":
        return 1.0 - avail.get(("Doubtful", unit), avail.get(("Doubtful", "*"), 0.05))
    if category == "cuestionable":
        return 1.0 - avail.get(("Questionable", unit), avail.get(("Questionable", "*"), 0.67))
    return 0.0


def team_units(engine, team: str, season: int, week: int, inj: dict | None, avail: dict):
    """Variables de bajas (unidades) y valor individual de cada ausente."""
    values = engine.pre.recent_values(team, season * 30 + week)
    missing = {}
    if inj:
        for p in inj["players"]:
            if p.get("position") == "QB" or not p.get("gsis_id"):
                continue
            pm = availability_p_miss(p["category"], p.get("position"), avail)
            if pm > 0:
                missing[p["gsis_id"]] = pm
    return values, missing, engine.pre.unit_features(values, missing)


def player_impacts(engine, sport, values: pd.DataFrame, inj: dict | None, avail: dict) -> dict:
    """Impacto calibrado (pts) de cada jugador si NO juega, con su probabilidad de jugar."""
    out = {}
    if not inj or values.empty:
        return out
    coef = sport.inj_coef
    for p in inj["players"]:
        gid = p.get("gsis_id")
        if not gid or p.get("position") == "QB":
            continue
        f = engine.pre.unit_features(values, {gid: 1.0})
        own = sum(coef[k] * v for k, v in injury_features(f, f).items() if not k.startswith("f_inj_opp"))
        opp = sum(coef[k] * v for k, v in injury_features(f, f).items() if k.startswith("f_inj_opp"))
        if abs(own) < 0.01 and abs(opp) < 0.01:
            continue
        out[gid] = {"points_own": round(own, 2), "points_opp": round(opp, 2),
                    "p_play": round(1 - availability_p_miss(p["category"], p.get("position"), avail), 3)}
    return out


def qb_scenarios(engine, team: str, inj: dict | None, qb_points, avail: dict) -> list[tuple[float, float, str]]:
    """[(prob, Δpuntos, etiqueta)] según la disponibilidad del QB titular en duda."""
    d = inj.get("unconfirmed_qb_detail") if inj else None
    if not d:
        return [(1.0, 0.0, "")]
    status = d["status"].split(" ")[0]
    key = "Doubtful" if status in ("Doubtful", "Out") else "Questionable"
    p_play = avail.get((key, "qb"), avail.get((key, "*"), 0.5))
    return [(p_play, 0.0, f"{d['name']} juega"), (1 - p_play, d["impact"], f"{d['name']} no juega")]


def data_quality() -> dict:
    now = datetime.now(timezone.utc)
    out = []
    for s in db.source_updates():
        try:
            age = (now - datetime.fromisoformat(s["updated_at"])).total_seconds() / 3600
        except ValueError:
            age = None
        lim = STALE_HOURS.get(s["source"])
        out.append({**s, "age_hours": round(age, 1) if age is not None else None,
                    "stale": bool(lim and age is not None and age > lim) or s["status"] != "ok"})
    stale = [s["source"] for s in out if s["stale"] and (s["source"] in STALE_HOURS or s["status"] != "ok")]
    return {"sources": out, "stale": stale, "quality": "Buena" if not stale else ("Parcial" if len(stale) <= 2 else "Deficiente")}


def predict(engine, game: dict, home: str, away: str, season: int, week: int, f_h: dict, f_a: dict,
            inj_h: dict | None, inj_a: dict | None, pace: float, seed: int, playoff: bool, wx: dict,
            p_original: float, detail: bool, snap, n_sims: int) -> dict | None:
    b = v2model.bundle()
    if b is None:
        return None
    sport, avail = b["sport"], b["availability"]
    qsnap = engine.qbm.at(season, week)
    vh, _, units_h = team_units(engine, home, season, week, inj_h, avail)
    va, _, units_a = team_units(engine, away, season, week, inj_a, avail)
    fi_h, fi_a = injury_features(units_h, units_a), injury_features(units_a, units_h)
    base_h = float(sport.pm.predict(pd.DataFrame([f_h]))[0]); base_a = float(sport.pm.predict(pd.DataFrame([f_a]))[0])
    inj_pts_h = float(sport.injury_points(pd.DataFrame([fi_h]))[0]); inj_pts_a = float(sport.injury_points(pd.DataFrame([fi_a]))[0])
    c = sport.inj_coef
    split = lambda fi, opp: sum(c[k] * v for k, v in fi.items() if k.startswith("f_inj_opp") == opp)
    # off_X: puntos que X pierde por sus bajas ofensivas; def_X: puntos que gana el rival por las bajas defensivas de X
    inj_split = {"off_home": split(fi_h, False), "def_home": split(fi_a, True),
                 "off_away": split(fi_a, False), "def_away": split(fi_h, True)}
    mu_h, mu_a = max(base_h + inj_pts_h, 3.0), max(base_a + inj_pts_a, 3.0)
    rain = weather_effect.adjustment(wx, bool(game.get("played")))
    if rain and rain["points_each"]:
        mu_h, mu_a = max(mu_h + rain["points_each"], 3.0), max(mu_a + rain["points_each"], 3.0)
    qpts_h = engine._qb_points(qsnap, home, sport.pm); qpts_a = engine._qb_points(qsnap, away, sport.pm)
    sc_h = qb_scenarios(engine, home, inj_h, qpts_h, avail); sc_a = qb_scenarios(engine, away, inj_a, qpts_a, avail)
    scenarios = [(ph * pa, dh, da) for (ph, dh, _), (pa, da, _) in itertools.product(sc_h, sc_a)]
    labels = [" · ".join(x for x in (lh, la) if x) for (_, _, lh), (_, _, la) in itertools.product(sc_h, sc_a)]
    sd = sport.sd_for_week(week) * b["sd_scale"]
    to_ref = snap.get("to_rate").mu if snap.get("to_rate") is not None else np.nan
    tm_h = float(f_h.get("f_to", np.nan) / to_ref) if to_ref and np.isfinite(f_h.get("f_to", np.nan)) else 1.0
    tm_a = float(f_a.get("f_to", np.nan) / to_ref) if to_ref and np.isfinite(f_a.get("f_to", np.nan)) else 1.0
    sim = simulate_v2(mu_h, mu_a, pace, sd, sd, sport.resid_corr, n=n_sims, playoff=playoff, seed=seed,
                      to_mult_a=tm_h, to_mult_b=tm_a, scenarios=scenarios if len(scenarios) > 1 else None)
    exp_h = mu_h + sum(w * dh for w, dh, _ in scenarios); exp_a = mu_a + sum(w * da for w, _, da in scenarios)
    p_sport = sim["p_a"] + sim["p_tie"] / 2

    mk = engine.market.game(game["game_id"]) if game.get("game_id") else {"p_home": None, "books": [], "history": []}
    p_market = mk.get("p_home")
    if p_market is not None and b["use_market"]:
        x = np.array([[ensemble.logit(p_sport), ensemble.logit(p_market)]]).reshape(1, -1)
        p_final = float(b["combiner"].predict_proba(x)[:, 1][0])
        final_src = "Deportivo v2 + mercado (combinación validada fuera de muestra)"
    else:
        p_final = p_sport
        final_src = "Deportivo v2 (sin línea de mercado disponible)" if p_market is None else "Deportivo v2"
    p_tie = sim["p_tie"]
    fav_home = p_final >= 0.5
    fav, dog = (home, away) if fav_home else (away, home)
    p_fav = max(p_final, 1 - p_final)

    # ---------------- vulnerabilidad del favorito y detector de sorpresas
    ev = db.kv_get("evaluation_v2") or {}
    rates = b.get("upset_rates", {})
    band = next((v for k, v in rates.items() if float(k.split("-")[0]) <= p_fav < float(k.split("-")[1]) + (0.01 if k.endswith("1.00") else 0)), None)
    mc = MatchupCache(snap)
    fav_f, dog_f = (f_h, f_a) if fav_home else (f_a, f_h)
    fav_i, dog_i = (fi_h, fi_a) if fav_home else (fi_a, fi_h)
    xf, xd = mc.features(fav, dog), mc.features(dog, fav)
    sig_f = engine.team_hist.signals(fav, season * 30 + week, vh if fav_home else va)
    sig_d = engine.team_hist.signals(dog, season * 30 + week, va if fav_home else vh)
    qb_cert = max(w for w, _, _ in (sc_h if fav_home else sc_a))
    row = {"logit_fav": float(ensemble.logit(p_fav)), "mkt_gap": ((p_market if fav_home else 1 - p_market) - p_fav) if p_market is not None else 0.0,
           "qb_cert_fav": qb_cert, "inj_fav": sum(fav_i.values()), "inj_dog": sum(dog_i.values()),
           "x_fav": sum(xf[k] for k in ("f_x_pass", "f_x_rush", "f_x_explosive") if np.isfinite(xf[k])),
           "x_dog": sum(xd[k] for k in ("f_x_pass", "f_x_rush", "f_x_explosive") if np.isfinite(xd[k])),
           "st_fav": xf["f_st"]}
    for s in UPSET_SIGNALS:
        row[f"{s}_fav"], row[f"{s}_dog"] = sig_f.get(s, np.nan), sig_d.get(s, np.nan)
    det = b["detector"]
    R = pd.DataFrame([row])
    p_det = float(det.predict(R)[0])
    contrib = sorted(det.contributions(R.iloc[0]).items(), key=lambda kv: -kv[1])
    readable = {"logit_fav": "probabilidad del favorito", "mkt_gap": "diferencia con el mercado", "qb_cert_fav": "certeza del QB del favorito",
                "inj_fav": "bajas del favorito", "inj_dog": "bajas del rival", "x_fav": "cruces tácticos del favorito",
                "x_dog": "cruces tácticos del rival", "st_fav": "equipos especiales del favorito",
                "u_volatility_fav": "volatilidad del favorito", "u_trend_fav": "tendencia reciente del favorito",
                "u_luck_fav": "suerte en el marcador del favorito (regresión)", "u_dependency_fav": "dependencia de un jugador (favorito)",
                "u_to_rate_fav": "pérdidas de balón del favorito", "u_volatility_dog": "volatilidad del rival",
                "u_trend_dog": "tendencia reciente del rival", "u_luck_dog": "suerte en el marcador del rival",
                "u_dependency_dog": "dependencia de un jugador (rival)", "u_to_rate_dog": "pérdidas de balón del rival"}
    label = ("Partido parejo" if p_fav < 0.55 else "Favorito ligero" if p_fav < 0.62 else
             "Favorito" if p_fav < 0.75 else "Favorito claro")
    vuln = {
        "favorite": fav, "underdog": dog, "p_favorite": round(p_fav, 4), "index": round((1 - p_fav) * 100, 1),
        "label": label, "historical_band": band,
        "detector_p_upset": round(p_det, 4),
        "detector_validated": bool(ev.get("upset", {}).get("adds_value", False)),
        "detector_factors": [{"factor": readable.get(k, k), "aporte": round(v, 3)} for k, v in contrib if v > 0.02 and k != "logit_fav"][:5],
        "note": ("El índice es la probabilidad calibrada de que gane el no favorito. El detector de factores adicionales "
                 "NO mejoró a esa probabilidad en la validación fuera de muestra, así que se muestra sólo como contexto."
                 if not ev.get("upset", {}).get("adds_value", False) else "Detector validado fuera de muestra."),
    }
    out = {
        "version": v2model.MODEL_VERSION, "model_created_at": b.get("created_at"),
        "sport": {"home_points": exp_h, "away_points": exp_a, "base_home": base_h, "base_away": base_a,
                  "inj_points_home": inj_pts_h, "inj_points_away": inj_pts_a, "inj_split": inj_split, "p_home": p_sport,
                  "rain": rain},
        "market": mk, "p_market": p_market, "p_final": p_final, "final_source": final_src,
        "p_home": p_final * (1 - p_tie), "p_away": (1 - p_final) * (1 - p_tie), "p_tie": p_tie,
        "p_original": p_original, "sim": sim, "vulnerability": vuln,
        "scenarios": [{"label": l or "Todos los titulares en duda juegan", "prob": w, "delta_home": dh, "delta_away": da}
                      for (w, dh, da), l in zip(scenarios, labels) if w >= 0.005],
        "injury_features": {"home": fi_h, "away": fi_a}, "inj_labels": INJ_LABELS,
    }
    if detail:
        out["player_impacts"] = {"home": player_impacts(engine, sport, vh, inj_h, avail),
                                 "away": player_impacts(engine, sport, va, inj_a, avail)}
        out["data_quality"] = data_quality()
        out["sources"] = SOURCES
    return out


def critic_and_uncertainty(v2: dict, home: str, away: str, contrib_h, contrib_a, matchups, inj_h, inj_a,
                           wx_known: bool, official: bool, min_games: int, new_qb: list[str]) -> tuple[dict, dict]:
    sc = []
    for s in v2["scenarios"]:
        if s["prob"] < 0.999 and (abs(s["delta_home"]) > 0 or abs(s["delta_away"]) > 0):
            sc.append({"label": f"Escenario '{s['label']}' (prob. {s['prob']:.0%})",
                       "delta_margin_home": s["delta_home"] - s["delta_away"]})
    for side, inj in (("home", inj_h), ("away", inj_a)):
        imp = v2.get("player_impacts", {}).get(side, {})
        for p in (inj or {}).get("players", []):
            i = imp.get(p.get("gsis_id"))
            if i and p["category"] in ("cuestionable", "probable") and (abs(i["points_own"]) + abs(i["points_opp"])) >= 0.3:
                d = (i["points_own"] if side == "home" else -i["points_own"]) - (i["points_opp"] if side == "home" else -i["points_opp"])
                sc.append({"label": f"Si {p['name']} ({p['position']}) no juega (prob. de jugar {i['p_play']:.0%})",
                           "delta_margin_home": d})
    margin = v2["sport"]["home_points"] - v2["sport"]["away_points"]
    votes = {"Modelo original (v1)": v2.get("p_original"), "Modelo deportivo v2": v2["sport"]["p_home"]}
    ctx = {"home": home, "away": away, "p_sport": v2["sport"]["p_home"], "p_market": v2["p_market"], "p_final": v2["p_final"],
           "margin_home": margin, "contrib_home": contrib_h, "contrib_away": contrib_a, "matchups": matchups,
           "inj_home": {"v2_points_off": v2["sport"]["inj_split"]["off_home"], "v2_points_def": v2["sport"]["inj_split"]["def_home"]},
           "inj_away": {"v2_points_off": v2["sport"]["inj_split"]["off_away"], "v2_points_def": v2["sport"]["inj_split"]["def_away"]},
           "model_votes": votes, "movement": (v2["market"] or {}).get("movement"),
           "weather_known": wx_known, "official_report": official, "min_games": min_games, "new_qb": new_qb,
           "scenarios": sc}
    cr = critique(ctx)
    p_fav = max(v2["p_final"], 1 - v2["p_final"])
    gap = abs(v2["sport"]["p_home"] - v2["p_market"]) if v2["p_market"] is not None else 0.0
    if p_fav < 0.58 or cr["verdict"].startswith("Incierto") or len(cr["missing"]) >= 2:
        level = "Alta"
    elif p_fav < 0.70 or cr["contradictions"] or gap >= 0.08:
        level = "Media"
    else:
        level = "Baja"
    unc = {"level": level, "margin_sd": v2["sim"]["margin_sd"], "sport_market_gap": gap,
           "reasons": cr["missing"] + cr["contradictions"][:2]}
    return cr, unc
