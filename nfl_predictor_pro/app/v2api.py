"""Vistas de la versión 2: Radar de Underdogs, Inteligencia de Mercado y Auditoría de Predicciones.

Sólo reorganizan resultados ya calculados por el motor (`Engine.predict_week`) y por la evaluación
fuera de muestra (`v2model.train_and_evaluate`). No generan probabilidades nuevas.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import db, live_v2, v2model, weather_effect
from .pregame import INJ_LABELS

PROB_LABELS = {
    "p_original": "Modelo original (v1)",
    "p_sport": "Modelo deportivo v2",
    "p_market": "Mercado sin margen",
    "p_final": "Probabilidad final publicada",
}


def _fav(p_home: float, home: str, away: str) -> tuple[str, str, float]:
    return (home, away, p_home) if p_home >= 0.5 else (away, home, 1 - p_home)


# ------------------------------------------------------------------ radar
def radar(engine, season: int, week: int) -> dict:
    games = engine.predict_week_cached(season, week)
    rows = []
    for g in games:
        gm, p, v2 = g["game"], g["projection"], g.get("v2") or {}
        vul = v2.get("vulnerability")
        if not vul:
            continue
        p_final = p.get("p_final") if p.get("p_final") is not None else p["p_home"] + p["p_tie"] / 2
        fav, dog, p_fav = _fav(p_final, gm["home"], gm["away"])
        sport_dog = None if p.get("p_sport") is None else (1 - p["p_sport"] if fav == gm["home"] else p["p_sport"])
        market_dog = None if p.get("p_market") is None else (1 - p["p_market"] if fav == gm["home"] else p["p_market"])
        signals = []
        if sport_dog is not None and market_dog is not None and abs(sport_dog - market_dog) >= 0.06:
            who = "el modelo deportivo" if sport_dog > market_dog else "el mercado"
            signals.append(f"{who} le da más opciones a {dog} ({sport_dog:.0%} deportivo vs {market_dog:.0%} mercado)")
        mv = ((v2.get("market") or {}).get("movement") or {}).get("spread_change_home")
        if mv:
            toward_dog = (mv < 0) if fav == gm["home"] else (mv > 0)
            if abs(mv) >= 1.0:
                signals.append(f"La línea se movió {abs(mv):.1f} pts hacia {dog if toward_dog else fav} desde la apertura")
        sc = [s for s in v2.get("scenarios", []) if 0.005 < s["prob"] < 0.995 and (s["delta_home"] or s["delta_away"])]
        for s in sc:
            signals.append(f"Escenario '{s['label']}' con probabilidad {s['prob']:.0%}")
        if g["upset_risk"]["flag"]:
            signals.extend(g["upset_risk"]["reasons"])
        rows.append({
            "game_id": gm["game_id"], "gameday": gm["gameday"], "gametime": gm.get("gametime"),
            "home": gm["home"], "away": gm["away"], "played": gm.get("played"),
            "home_score": gm.get("home_score"), "away_score": gm.get("away_score"),
            "favorite": fav, "underdog": dog, "p_favorite": round(p_fav, 4), "p_underdog": round(1 - p_fav, 4),
            "p_underdog_sport": None if sport_dog is None else round(sport_dog, 4),
            "p_underdog_market": None if market_dog is None else round(market_dog, 4),
            "index": vul["index"], "label": vul["label"], "historical_band": vul.get("historical_band"),
            "detector_p_upset": vul.get("detector_p_upset"), "detector_factors": vul.get("detector_factors", []),
            "flag_60": g["upset_risk"]["flag"], "signals": signals, "status": g["status"],
            "uncertain": p_fav < 0.58,
        })
    rows.sort(key=lambda r: -r["index"])
    ev = v2model.evaluation() or {}
    up = ev.get("upset", {})
    return {
        "season": season, "week": week, "games": rows,
        "validation": {
            "detector_adds_value": bool(up.get("adds_value")), "rule_60": up.get("rule_60"), "detector": up.get("detector"),
            "fav60_alerted": up.get("fav60_alerted"), "fav60_not_alerted": up.get("fav60_not_alerted"),
            "logloss_model_implied": up.get("logloss_model_implied"), "logloss_detector": up.get("logloss_detector"),
            "upset_rate": up.get("upset_rate"), "games": up.get("games"),
        },
        "note": ("El índice de vulnerabilidad es la probabilidad final calibrada de que gane el no favorito (0–100). "
                 "Separa un partido parejo (índice ≥ 42) de un favorito claro (índice < 25). Las señales listadas son "
                 "hechos medibles del partido; el detector de factores adicionales no superó a la probabilidad calibrada "
                 "fuera de muestra y por eso no modifica el índice."),
    }


# ------------------------------------------------------------------ mercado
def market_week(engine, season: int, week: int) -> dict:
    games = engine.predict_week_cached(season, week)
    rows = []
    for g in games:
        gm, p, v2 = g["game"], g["projection"], g.get("v2") or {}
        mk = v2.get("market") or {}
        gap = None
        if p.get("p_sport") is not None and p.get("p_market") is not None:
            gap = p["p_sport"] - p["p_market"]
        rows.append({
            "game_id": gm["game_id"], "gameday": gm["gameday"], "home": gm["home"], "away": gm["away"],
            "played": gm.get("played"), "p_sport": p.get("p_sport"), "p_market": p.get("p_market"),
            "p_final": p.get("p_final"), "p_original": (g.get("original") or {}).get("p_home"),
            "gap_sport_market": gap, "books": mk.get("books", []), "nflverse": mk.get("nflverse"),
            "history": mk.get("history", []), "movement": mk.get("movement"),
            "p_market_source": mk.get("p_home_source"), "sources": mk.get("sources", []),
            "model_spread_home": p["spread_home"], "model_total": p["total"],
        })
    ev = v2model.evaluation() or {}
    tt = ev.get("test_table", {})
    comb = ev.get("combiner") or {}
    import os
    return {
        "season": season, "week": week, "games": rows,
        "comparison": {k: {m: tt[k].get(m) for m in ("games", "accuracy", "brier", "log_loss")} | {"label": tt[k].get("label")}
                       for k in ("original", "ridge_inj", "market", "combinado") if k in tt},
        "combiner": comb, "use_market": ev.get("use_market"),
        "odds_api_enabled": bool(os.environ.get("NFLPP_ODDS_API_KEY")),
        "method": [
            "Probabilidad implícita = 100/(ML+100) para momios positivos y −ML/(−ML+100) para negativos.",
            "Margen (vig) eliminado de forma proporcional: p_local / (p_local + p_visitante).",
            "Consenso = promedio de las casas disponibles. Hoy ESPN sólo expone DraftKings (apertura y actual); "
            "con NFLPP_ODDS_API_KEY se agregan más casas de The Odds API.",
            "Historial de movimiento = instantáneas que esta app guarda en cada actualización (no se reconstruye "
            "un historial que no se observó).",
            "Números clave del spread: 3, 7, 10, 6, 4, 14, 1. Del total: 37, 41, 43, 44, 47, 51.",
            "El modelo deportivo NO usa el mercado. La versión informada por el mercado es una regresión logística sobre "
            "[logit(p_deportiva), logit(p_mercado)] ajustada sólo en temporadas de validación.",
        ],
        "limits": ("Sin porcentajes de boletos/dinero no se puede identificar movimiento inverso ni atribuir un movimiento a "
                   "dinero profesional; la app sólo describe el movimiento observado."),
    }


# ------------------------------------------------------------------ auditoría
def _score(p: np.ndarray, y: np.ndarray) -> dict:
    p = np.clip(p.astype(float), 1e-6, 1 - 1e-6)
    return {"games": int(len(p)), "accuracy": float(np.mean((p >= 0.5) == (y == 1))),
            "brier": float(np.mean((p - y) ** 2)),
            "log_loss": float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))}


def _last_pregame(log: pd.DataFrame) -> pd.DataFrame:
    log = log[log["created_at"] < log["kickoff_utc"]]
    return log.sort_values("id").groupby("game_id").tail(1)


def audit(engine) -> dict:
    ev = v2model.evaluation() or {}
    log = db.read_df("SELECT id, game_id, season, week, kickoff_utc, created_at, home_team, away_team, pred_home, pred_away,"
                     " p_home, p_tie, status, model_version, p_sport, p_market, p_final, p_original FROM prediction_log")
    sched = engine.schedule[["game_id", "home_score", "away_score"]]
    live: dict = {"by_version": {}, "same_games_v2": None, "versions": []}
    if not log.empty:
        log["model_version"] = log["model_version"].fillna("v1").replace({None: "v1"})
        log.loc[~log["model_version"].isin(["v2"]), "model_version"] = "v1"
        for ver, sub in log.groupby("model_version"):
            last = _last_pregame(sub).merge(sched, on="game_id")
            done = last[last["home_score"].notna() & (last["home_score"] != last["away_score"])]
            info = {"forecasts": int(len(sub)), "games": int(last["game_id"].nunique()), "finished": int(len(done))}
            if len(done):
                y = (done["home_score"] > done["away_score"]).astype(int).to_numpy()
                info.update(_score(done["p_home"].to_numpy(), y))
                info["mae_points"] = float(np.mean(np.abs(np.r_[done["pred_home"] - done["home_score"],
                                                                 done["pred_away"] - done["away_score"]])))
            live["by_version"][ver] = info
        v2l = _last_pregame(log[log["model_version"] == "v2"]).merge(sched, on="game_id")
        v2l = v2l[v2l["home_score"].notna() & (v2l["home_score"] != v2l["away_score"])]
        cols = [c for c in ("p_original", "p_sport", "p_market", "p_final") if c in v2l]
        if len(v2l):
            same = v2l.dropna(subset=cols)
            y = (same["home_score"] > same["away_score"]).astype(int).to_numpy()
            live["same_games_v2"] = {"games": int(len(same)),
                                     "models": {c: {"label": PROB_LABELS[c], **_score(same[c].to_numpy(), y)} for c in cols}
                                     if len(same) else {}}
        # Versionado: cuántas versiones de pronóstico tiene cada partido y cómo cambió la probabilidad.
        cur = log.sort_values("id")
        for gid, sub in cur.groupby("game_id"):
            if len(sub) < 1:
                continue
            first, last = sub.iloc[0], sub.iloc[-1]
            live["versions"].append({"game_id": gid, "season": int(first["season"]), "week": int(first["week"]),
                                     "home": first["home_team"], "away": first["away_team"], "n": int(len(sub)),
                                     "first_at": first["created_at"], "last_at": last["created_at"],
                                     "p_first": float(first["p_home"]), "p_last": float(last["p_home"]),
                                     "model_versions": sorted(sub["model_version"].unique().tolist())})
        live["versions"].sort(key=lambda r: r["last_at"], reverse=True)
        live["versions"] = live["versions"][:80]
    tt = ev.get("test_table", {})
    paired = paired_tests(ev.get("test_seasons") or [])
    decisions = []
    base = tt.get("original")
    if base:
        for k, r in tt.items():
            if k == "original":
                continue
            z = paired.get(("original", k))
            if z is not None:
                if z["z"] <= -1.96:
                    verdict = "Mejor que el original (diferencia significativa)"
                elif z["z"] >= 1.96:
                    verdict = "Peor que el original (diferencia significativa)"
                else:
                    verdict = ("Equivalente al original: " + ("ligeramente mejor" if z["d"] < 0 else "ligeramente peor") +
                               ", pero la diferencia no es significativa")
            else:
                better = r["log_loss"] < base["log_loss"] and r["brier"] < base["brier"]
                verdict = ("Ligeramente mejor sin prueba pareada: no se declara superior" if better
                           else "No supera al original fuera de muestra")
            decisions.append({"model": k, "label": r.get("label", k), "z": None if z is None else z["z"],
                              "d_brier": r["brier"] - base["brier"], "d_log_loss": r["log_loss"] - base["log_loss"],
                              "verdict": verdict})
    extra = []
    for a, b, txt in (("ridge_inj", "combinado", "Deportivo v2 + mercado vs deportivo v2"),
                      ("market", "combinado", "Deportivo v2 + mercado vs mercado solo"),
                      ("ridge_inj", "market", "Mercado solo vs deportivo v2")):
        z = paired.get((a, b))
        if z:
            extra.append({"label": txt, **z})
    return {
        "evaluation": ev, "decisions": decisions, "paired": extra, "live": live, "inj_labels": INJ_LABELS,
        "weather_effect": weather_effect.effect(),
        "data_quality": live_v2.data_quality(),
        "separation": ("La evaluación fuera de muestra (backtest estricto) reconstruye cada partido con información previa al "
                       "juego: QB esperado según la última titularidad y el reporte final, clima observado con el ruido de un "
                       "pronóstico, y líneas de mercado sólo para la versión informada por el mercado. Los pronósticos en vivo "
                       "son los que la app guardó antes del inicio de cada partido; se miden por separado y nunca se mezclan."),
    }


def paired_tests(test_seasons: list[int]) -> dict:
    """Prueba pareada de log-loss por partido entre modelos, en las temporadas de prueba.

    z = media(Δlog-loss) / error estándar; |z| ≥ 1.96 ≈ diferencia significativa al 5%.
    """
    if not db.table_exists("backtest_v2_games") or not test_seasons:
        return {}
    G = db.read_table("backtest_v2_games")
    cols = {k: f"p_{k}" for k in ("original", "ridge_inj", "deportivo_cal", "market", "combinado", "elo", "xgb", "lgbm")}
    cols = {k: c for k, c in cols.items() if c in G}
    T = G[G["season"].isin(test_seasons)].dropna(subset=list(cols.values()))
    T = T[T["pts_a"] != T["pts_b"]]
    if T.empty:
        return {}
    y = (T["pts_a"] > T["pts_b"]).astype(int).to_numpy()

    def ll(p):
        p = np.clip(p.astype(float), 1e-6, 1 - 1e-6)
        return -(y * np.log(p) + (1 - y) * np.log(1 - p))
    L = {k: ll(T[c].to_numpy()) for k, c in cols.items()}
    out = {}
    for a in L:
        for b in L:
            if a != b:
                d = L[b] - L[a]
                se = d.std(ddof=1) / math.sqrt(len(d))
                out[(a, b)] = {"d": float(d.mean()), "z": float(d.mean() / se) if se > 0 else 0.0, "games": int(len(d))}
    return out


def game_versions(game_id: str) -> list[dict]:
    df = db.read_df("SELECT id, created_at, kickoff_utc, status, confidence, pred_home, pred_away, p_home, p_tie, model_version,"
                    " p_sport, p_market, p_final, p_original, inputs_hash FROM prediction_log WHERE game_id=? ORDER BY id",
                    (game_id,))
    out = []
    for r in df.to_dict("records"):
        out.append({k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in r.items()}
                   | {"pregame": r["created_at"] < r["kickoff_utc"], "model_version": r.get("model_version") or "v1"})
    return out
