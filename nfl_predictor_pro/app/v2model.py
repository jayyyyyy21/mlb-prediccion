"""Entrenamiento y uso en producción de la versión 2.

python -m app.cli evaluate:
1. Construye variables estrictas (sólo información previa a cada partido).
2. Evalúa todos los modelos walk-forward (ensemble.evaluate) y el detector de sorpresas.
3. Entrena los modelos de producción con todas las temporadas y guarda:
   data/models/v2.pkl  y  la evaluación en la tabla kv (evaluation_v2).
"""
from __future__ import annotations

import logging
import time

import numpy as np
import pandas as pd

from . import data, db, ensemble, v2features
from .config import CURRENT_SEASON, DATA_DIR, FIRST_SEASON
from .market import MarketData
from .pregame import PregameData
from .qb import QBModel, starters_from_schedule

log = logging.getLogger(__name__)
MODEL_PATH = DATA_DIR / "models" / "v2.pkl"
MODEL_VERSION = "v2"


def train_and_evaluate(val: list[int] | None = None, test: list[int] | None = None) -> dict:
    t0 = time.time()
    data.clear_cache()
    sched, tg_all, tg = data.load()
    params = db.kv_get("model_params") or {}
    if not params:
        raise RuntimeError("Primero calibre el modelo original: python -m app.cli backtest")
    val = val or [FIRST_SEASON + 3, FIRST_SEASON + 4, FIRST_SEASON + 5]
    test = test or list(range(max(val) + 1, CURRENT_SEASON + 1))
    pre = PregameData()
    qbm = QBModel(db.read_table("qb_games"), params["half_life"])
    starters = starters_from_schedule(sched[sched["home_score"].notna()])
    log.info("variables estrictas…")
    feat = v2features.build(tg_all, tg, params, FIRST_SEASON + 1, pre, qbm, starters, strict=True)
    log.info("variables retrospectivas (para medir la fuga del backtest anterior)…")
    feat_retro = v2features.build(tg_all, tg, params, FIRST_SEASON + 1, pre, qbm, starters, strict=False)
    md = MarketData()
    mp = {g: md.historical_prob(g) for g in feat["game_id"].unique()}
    mp = {k: v for k, v in mp.items() if v is not None}
    R = ensemble.evaluate(feat, None, sched, mp, val, test, ridge=params["ridge_beta"], log=log.info)
    G = R["G"]
    final_col = "p_combinado" if R["use_market"] else "p_ridge_inj"
    U = ensemble.upset_frame(G, feat, final_col)
    upset_eval = ensemble.evaluate_upsets(U, val, test)

    # Fuga del backtest anterior: modelo original con información retrospectiva vs. estricta (mismos partidos)
    same_ids = set(G.loc[G["season"].isin(test) & G["p_market"].notna(), "game_id"])
    leak = {}
    for lab, F in (("retrospectiva", feat_retro), ("estricta", feat)):
        gs = []
        for s in test:
            tr, cu = F[F["season"] < s], F[F["season"] == s]
            m = ensemble.fit_point_model("original", tr, params["ridge_beta"])
            g = ensemble.pair_games(cu, m.predict(cu)); g["p"] = ensemble.point_probs(g, m, R["sd_choice"]["original"])
            gs.append(g)
        g = pd.concat(gs); g = g[g["game_id"].isin(same_ids)]
        leak[lab] = ensemble.metrics(g["p"].to_numpy(), g, g["pred_a"], g["pred_b"])

    # ----------------------------------------------------- modelos de producción (todas las temporadas)
    prod_sport = ensemble.fit_point_model("ridge_inj", feat, params["ridge_beta"])
    from sklearn.linear_model import LogisticRegression
    y = np.where(G["pts_a"] > G["pts_b"], 1.0, np.where(G["pts_a"] < G["pts_b"], 0.0, 0.5))
    m = G["p_market"].notna().to_numpy() & (y != 0.5)
    combiner = LogisticRegression(C=1e6, max_iter=1000).fit(
        np.column_stack([ensemble.logit(G.loc[m, "p_ridge_inj"]), ensemble.logit(G.loc[m, "p_market"])]), y[m].astype(int))
    detector = ensemble.UpsetDetector().fit(U[U["season"] >= min(val)])
    bundle = {
        "version": MODEL_VERSION, "created_at": db.utcnow(), "sport": prod_sport,
        "sd_scale": R["sd_choice"]["ridge_inj"], "combiner": combiner, "use_market": R["use_market"],
        "detector": detector, "availability": pre.avail,
        "upset_rates": _upset_rates(G, final_col, test),
    }
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    ensemble.save(bundle, MODEL_PATH)

    keep = ["game_id", "season", "week", "team_a", "team_b", "pts_a", "pts_b", "pred_a_ridge_inj", "pred_b_ridge_inj",
            "p_original", "p_ridge_inj", "p_deportivo_cal", "p_market", "p_combinado", "p_elo", "p_xgb", "p_lgbm"]
    db.write_df(G[keep], "backtest_v2_games")
    report = {
        "created_at": db.utcnow(), "version": MODEL_VERSION, "validation_seasons": val, "test_seasons": test,
        "n_same_games": R["n_same_games"], "test_table": R["test_table"], "val_table": R["val_table"],
        "by_season": R["by_season"], "ensemble_weights": R["weights"], "sd_choice": R["sd_choice"], "elo": R["elo"],
        "use_market": R["use_market"], "use_platt": R["use_platt"], "upset": upset_eval, "leak": leak,
        "injury_coef": prod_sport.inj_coef, "availability": {f"{k[0]}|{k[1]}": v for k, v in pre.avail.items()},
        "combiner": {"intercept": float(combiner.intercept_[0]), "w_sport": float(combiner.coef_[0][0]),
                     "w_market": float(combiner.coef_[0][1])},
        "final_model": "Deportivo v2 + mercado" if R["use_market"] else "Deportivo v2",
        "runtime_s": round(time.time() - t0, 1),
    }
    db.kv_set("evaluation_v2", report)
    return report


def _upset_rates(G: pd.DataFrame, col: str, test: list[int]) -> dict:
    T = G[G["season"].isin(test)]
    p = T[col].to_numpy(); fav = np.maximum(p, 1 - p)
    res = np.where(T["pts_a"] > T["pts_b"], 1.0, np.where(T["pts_a"] < T["pts_b"], 0.0, 0.5))
    lost = np.where(p >= 0.5, res, 1 - res) == 0
    out = {}
    for lo, hi in ((0.5, 0.55), (0.55, 0.6), (0.6, 0.65), (0.65, 0.7), (0.7, 0.8), (0.8, 1.01)):
        m = (fav >= lo) & (fav < hi)
        if m.sum():
            out[f"{lo:.2f}-{min(hi, 1):.2f}"] = {"n": int(m.sum()), "favorite_lost": float(lost[m].mean())}
    return out


_BUNDLE: dict | None = None


def bundle() -> dict | None:
    global _BUNDLE
    if _BUNDLE is None and MODEL_PATH.exists():
        _BUNDLE = ensemble.load(MODEL_PATH)
    return _BUNDLE


def evaluation() -> dict | None:
    """Resultados de la última evaluación fuera de muestra (kv `evaluation_v2`)."""
    return db.kv_get("evaluation_v2")


def reset() -> None:
    global _BUNDLE
    _BUNDLE = None
