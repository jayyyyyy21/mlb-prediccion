"""Métricas de rendimiento y calibración (predicciones reales y backtest)."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sqlalchemy import select, text

from .db import BacktestResult, Prediction, SessionLocal, engine

BINS = [0.6, 0.7, 0.8, 0.9, 0.95, 1.0001]
FINE_BINS = np.round(np.arange(0.0, 1.0001, 0.05), 2)


def _metrics(p: np.ndarray, y: np.ndarray) -> dict:
    if len(p) == 0:
        return {"n": 0}
    pc = np.clip(p, 1e-6, 1 - 1e-6)
    return {
        "n": int(len(p)),
        "hits": int(y.sum()),
        "hit_rate": round(float(y.mean()), 4),
        "avg_probability": round(float(p.mean()), 4),
        "brier": round(float(np.mean((p - y) ** 2)), 5),
        "log_loss": round(float(-np.mean(y * np.log(pc) + (1 - y) * np.log(1 - pc))), 5),
    }


def _calibration(p: np.ndarray, y: np.ndarray, bins=FINE_BINS) -> list[dict]:
    out = []
    for a, b in zip(bins[:-1], bins[1:]):
        m = (p >= a) & (p < b)
        if m.sum() == 0:
            continue
        out.append({"bin": f"{a * 100:.0f}-{min(b, 1) * 100:.0f}", "predicted": round(float(p[m].mean()), 4),
                    "observed": round(float(y[m].mean()), 4), "n": int(m.sum())})
    return out


def _by(df: pd.DataFrame, col: str, pcol: str, min_n: int = 1) -> list[dict]:
    out = []
    for k, g in df.groupby(col):
        if len(g) < min_n:
            continue
        out.append({col: k, **_metrics(g[pcol].to_numpy(float), g["hit"].to_numpy(float))})
    if col == "range":
        return sorted(out, key=lambda r: r["range"])
    return sorted(out, key=lambda r: -r["n"])


def _projection_errors(df: pd.DataFrame) -> list[dict]:
    d = df.drop_duplicates(["game_id", "player_id", "stat"])
    out = []
    for st, g in d.groupby("stat"):
        e = g["actual"].to_numpy(float) - g["projection"].to_numpy(float)
        out.append({"stat": st, "n": int(len(g)), "mae": round(float(np.mean(np.abs(e))), 3),
                    "rmse": round(float(np.sqrt(np.mean(e**2))), 3), "bias": round(float(np.mean(e)), 3)})
    return out


def _range_label(p: float) -> str:
    for a, b, name in ((0.95, 2, "95-100"), (0.9, 0.95, "90-94.9"), (0.8, 0.9, "80-89.9"), (0.7, 0.8, "70-79.9"), (0.6, 0.7, "60-69.9")):
        if a <= p < b:
            return name
    return "<60"


def live_performance() -> dict:
    q = select(
        Prediction.game_id, Prediction.player_id, Prediction.player_name, Prediction.team_id, Prediction.stat,
        Prediction.threshold, Prediction.probability, Prediction.projection, Prediction.actual, Prediction.hit,
        Prediction.local_date, Prediction.tier,
    ).where(Prediction.status == "published", Prediction.superseded.is_(False), Prediction.hit.is_not(None),
            Prediction.void_reason.is_(None))
    df = pd.read_sql(q, engine)
    with SessionLocal() as s:
        emitted = s.query(Prediction).filter(Prediction.status == "published", Prediction.superseded.is_(False)).count()
        voided = s.query(Prediction).filter(Prediction.void_reason.is_not(None), Prediction.status == "published").count()
    if df.empty:
        return {"emitted": emitted, "graded": 0, "voided": voided, "overall": {"n": 0},
                "note": "Aún no hay predicciones publicadas con resultado. Las métricas aparecerán cuando terminen los partidos."}
    df["hit"] = df["hit"].astype(float)
    df["range"] = df["probability"].map(_range_label)
    return {
        "emitted": emitted, "graded": int(len(df)), "voided": voided,
        "overall": _metrics(df["probability"].to_numpy(float), df["hit"].to_numpy(float)),
        "calibration": _calibration(df["probability"].to_numpy(float), df["hit"].to_numpy(float)),
        "by_range": _by(df, "range", "probability"),
        "by_stat": _by(df, "stat", "probability"),
        "by_team": _by(df, "team_id", "probability"),
        "by_player": _by(df, "player_name", "probability", min_n=3)[:50],
        "projection_errors": _projection_errors(df),
        "by_date": _by(df, "local_date", "probability"),
    }


def backtest_performance() -> dict:
    df = pd.read_sql(text("SELECT game_id, player_id, team_id, stat, threshold, probability_raw, probability_cal, projection, actual, hit, local_date FROM backtest_results"), engine)
    if df.empty:
        return {"n": 0, "note": "Backtest no ejecutado todavía."}
    df["hit"] = df["hit"].astype(float)
    raw = df
    cal = df[df["probability_cal"].notna()].copy()
    out = {
        "period": [str(df["local_date"].min()), str(df["local_date"].max())],
        "player_games": int(df.drop_duplicates(["game_id", "player_id"]).shape[0]),
        "raw": {
            "overall": _metrics(raw["probability_raw"].to_numpy(float), raw["hit"].to_numpy(float)),
            "calibration": _calibration(raw["probability_raw"].to_numpy(float), raw["hit"].to_numpy(float)),
        },
        "projection_errors": _projection_errors(df),
    }
    if not cal.empty:
        pub = cal[cal["probability_cal"] >= 0.6].copy()
        pub["range"] = pub["probability_cal"].map(_range_label)
        out["calibrated"] = {
            "note": "Probabilidad calibrada con isotónica ajustada SOLO con meses anteriores (fuera de muestra).",
            "overall": _metrics(cal["probability_cal"].to_numpy(float), cal["hit"].to_numpy(float)),
            "calibration": _calibration(cal["probability_cal"].to_numpy(float), cal["hit"].to_numpy(float)),
            "published_like": _metrics(pub["probability_cal"].to_numpy(float), pub["hit"].to_numpy(float)),
            "by_range": _by(pub, "range", "probability_cal"),
            "by_stat": _by(pub, "stat", "probability_cal"),
            "by_team": _by(pub, "team_id", "probability_cal"),
        }
    return out
