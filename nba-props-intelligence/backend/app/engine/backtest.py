"""Backtest cronológico (walk-forward) y ajuste de la calibración.

Para cada mes M: los modelos se entrenan SOLO con partidos anteriores al inicio de M; las variables
de cada partido de M usan solo partidos anteriores a ese partido. La calibración aplicada a M se
ajusta solo con resultados de backtest de meses anteriores a M.

Supuesto documentado: en el backtest se conoce qué compañeros no jugaron (en vivo, esa información
procede del reporte de lesiones previo al partido) y la predicción se evalúa solo si el jugador
disputó minutos (en caso contrario la predicción se anula, como en la práctica habitual).
"""
from __future__ import annotations

import logging
import uuid

import numpy as np
import pandas as pd
from sqlalchemy import delete

from ..db import BacktestResult, SessionLocal
from .calibration import Calibrator, fit_isotonic
from .features import build_features, load_frames
from .models import fit_engine
from .simulate import ALL_STATS, LADDERS, prepare, simulate

log = logging.getLogger(__name__)


def month_starts(first: pd.Timestamp, last: pd.Timestamp) -> list[pd.Timestamp]:
    out = []
    m = pd.Timestamp(year=first.year, month=first.month, day=1, tz="UTC")
    while m <= last:
        out.append(m)
        m = m + pd.offsets.MonthBegin(1)
    return out


def run_backtest(start: str, end: str | None = None, n_sims: int = 4000, seasons=(2026, 2027)) -> dict:
    fr = load_frames(list(seasons))
    fr.pg = fr.pg[fr.pg["season_type"].isin([2, 3])]
    F = build_features(fr)
    real = F[~F["synthetic"].astype(bool)]
    first = pd.Timestamp(start, tz="UTC")
    last = pd.Timestamp(end, tz="UTC") if end else real["start_time"].max()
    run_id = uuid.uuid4().hex[:12]
    with SessionLocal() as s:
        s.execute(delete(BacktestResult))
        s.commit()
    hist_p: dict[str, list] = {st: [] for st in ALL_STATS}
    hist_y: dict[str, list] = {st: [] for st in ALL_STATS}
    total = 0
    for m0 in month_starts(first, last):
        m1 = m0 + pd.offsets.MonthBegin(1)
        rows = F[(F["start_time"] >= m0) & (F["start_time"] < m1) & (F["start_time"] <= last) & F["played"]
                 & ~F["synthetic"].astype(bool) & (F["n_prev_games"] >= 5)]
        if rows.empty:
            continue
        try:
            E = fit_engine(F, m0, label=str(m0.date()))
        except ValueError as e:
            log.warning("mes %s sin entrenamiento: %s", m0.date(), e)
            continue
        cal = Calibrator({st: m for st in ALL_STATS if (m := fit_isotonic(np.array(hist_p[st]), np.array(hist_y[st])))})
        P = prepare(E, rows)
        out = []
        for i in range(len(P.rows)):
            r = P.rows.iloc[i]
            sim = simulate(E, P, i, n_sims, seed=i + 17)
            actual = {
                "pts": r["pts"], "tpm": r["tpm"], "oreb": r["oreb"], "dreb": r["dreb"], "ast": r["ast"],
                "stl": r["stl"], "blk": r["blk"],
            }
            actual["reb"] = actual["oreb"] + actual["dreb"]
            actual["pra"] = actual["pts"] + actual["reb"] + actual["ast"]
            actual["pr"] = actual["pts"] + actual["reb"]
            actual["pa"] = actual["pts"] + actual["ast"]
            actual["ra"] = actual["reb"] + actual["ast"]
            tens = sum(v >= 10 for v in (actual["pts"], actual["reb"], actual["ast"], actual["stl"], actual["blk"]))
            actual["dd"] = int(tens >= 2)
            actual["td"] = int(tens >= 3)
            for st in ALL_STATS:
                x = sim.samples[st]
                mean = float(x.mean())
                for k in LADDERS[st]:
                    p = float(np.mean(x >= k))
                    if p < 0.30 or p > 0.999:
                        continue
                    hit = bool(actual[st] >= k)
                    out.append(BacktestResult(
                        run_id=run_id, game_id=r["game_id"], local_date=str(r["local_date"]), player_id=r["player_id"],
                        player_name="", team_id=r["team_id"], stat=st, threshold=float(k), probability_raw=p,
                        probability_cal=float(cal(st, p)) if cal.has(st) else None,
                        projection=mean, actual=float(actual[st]), hit=hit,
                    ))
                    hist_p[st].append(p)
                    hist_y[st].append(float(hit))
        with SessionLocal() as s:
            s.add_all(out)
            s.commit()
        total += len(out)
        log.info("backtest %s: %d jugadores, %d filas", m0.date(), len(P.rows), len(out))
    # Calibración final (para las predicciones en vivo) con todo el histórico de backtest
    maps, n_by = {}, {}
    for st in ALL_STATS:
        m = fit_isotonic(np.array(hist_p[st]), np.array(hist_y[st]))
        if m:
            maps[st] = m
            n_by[st] = len(hist_p[st])
    cal = Calibrator(maps, through=str(last.date()))
    cal.save(n_by)
    return {"run_id": run_id, "rows": total, "calibrated_stats": sorted(maps)}
