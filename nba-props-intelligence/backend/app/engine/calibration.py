"""Calibración isotónica por estadística (ajustada solo con resultados de backtest cronológico)."""
from __future__ import annotations

import numpy as np
from sklearn.isotonic import IsotonicRegression
from sqlalchemy import delete, select

from ..db import CalibrationModel, SessionLocal

MIN_N = 400


def fit_isotonic(p: np.ndarray, y: np.ndarray) -> tuple[list[float], list[float]] | None:
    if len(p) < MIN_N:
        return None
    iso = IsotonicRegression(y_min=0.0, y_max=1.0, increasing=True, out_of_bounds="clip")
    iso.fit(p, y)
    xs = np.asarray(iso.X_thresholds_, float)
    ys = np.asarray(iso.y_thresholds_, float)
    return xs.tolist(), ys.tolist()


def apply_map(x: list[float] | None, y: list[float] | None, p: float | np.ndarray):
    if not x:
        return p
    return np.interp(p, x, y)


class Calibrator:
    def __init__(self, maps: dict[str, tuple[list[float], list[float]]] | None = None, through: str | None = None):
        self.maps = maps or {}
        self.through = through

    def __call__(self, stat: str, p):
        m = self.maps.get(stat)
        if not m:
            return p
        return apply_map(m[0], m[1], p)

    def has(self, stat: str) -> bool:
        return stat in self.maps

    @staticmethod
    def load() -> "Calibrator":
        with SessionLocal() as s:
            rows = s.scalars(select(CalibrationModel)).all()
        return Calibrator({r.stat: (r.x, r.y) for r in rows}, max((r.fitted_through for r in rows), default=None))

    def save(self, n_by_stat: dict[str, int]) -> None:
        with SessionLocal() as s:
            s.execute(delete(CalibrationModel))
            for st, (x, y) in self.maps.items():
                s.add(CalibrationModel(stat=st, x=x, y=y, n=n_by_stat.get(st, 0), fitted_through=self.through or ""))
            s.commit()
