"""Recalibración de probabilidades y combinación modelo + mercado.

Todo se ajusta en el periodo de VALIDACIÓN y se evalúa en el de PRUEBA.

* 1X2: q_k ∝ p_k^a · e^{b·[k = empate]}. a > 1 hace el modelo más decidido
  (corrige que sea demasiado prudente con los favoritos); b ajusta el empate.
* Binarios (más de 2,5, ambos marcan): Platt, q = σ(a·logit p + b).
* Mercado: agregación logarítmica q ∝ p_modelo^w · p_mercado^(1−w), con w
  estimado por máxima verosimilitud. w = 1 → solo modelo; w = 0 → solo mercado.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import optimize

EPS = 1e-9


def apply_1x2(p, a: float = 1.0, b: float = 0.0) -> list[float]:
    p = np.clip(np.asarray(p, float), EPS, 1)
    q = p ** a * np.exp([0.0, b, 0.0])
    return list(q / q.sum())


def fit_1x2(P: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    P = np.clip(P, EPS, 1)

    def nll(x):
        a, b = x
        q = P ** a * np.exp(np.array([0.0, b, 0.0]))
        q /= q.sum(axis=1, keepdims=True)
        return -np.mean(np.log(q[np.arange(len(y)), y]))

    r = optimize.minimize(nll, [1.0, 0.0], method="L-BFGS-B", bounds=[(0.5, 2.5), (-0.5, 0.5)])
    return float(r.x[0]), float(r.x[1])


def _logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def apply_platt(p: float, a: float = 1.0, b: float = 0.0) -> float:
    return float(1 / (1 + math.exp(-(a * float(_logit(p)) + b))))


def fit_platt(p: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    z = _logit(np.asarray(p, float))

    def nll(x):
        a, b = x
        q = np.clip(1 / (1 + np.exp(-(a * z + b))), 1e-9, 1 - 1e-9)
        return -np.mean(y * np.log(q) + (1 - y) * np.log(1 - q))

    r = optimize.minimize(nll, [1.0, 0.0], method="L-BFGS-B", bounds=[(0.3, 3.0), (-1.0, 1.0)])
    return float(r.x[0]), float(r.x[1])


def pool(pm, pk, w: float) -> list[float]:
    pm = np.clip(np.asarray(pm, float), EPS, 1)
    pk = np.clip(np.asarray(pk, float), EPS, 1)
    q = pm ** w * pk ** (1 - w)
    return list(q / q.sum())


def pool_binary(pm: float, pk: float, w: float) -> float:
    return pool([pm, 1 - pm], [pk, 1 - pk], w)[0]


def fit_pool(PM: np.ndarray, PK: np.ndarray, y: np.ndarray) -> float:
    PM, PK = np.clip(PM, EPS, 1), np.clip(PK, EPS, 1)

    def nll(w):
        q = PM ** w * PK ** (1 - w)
        q /= q.sum(axis=1, keepdims=True)
        return -np.mean(np.log(q[np.arange(len(y)), y]))

    r = optimize.minimize_scalar(nll, bounds=(0.0, 1.0), method="bounded")
    return float(r.x)


def logloss_1x2(P, y) -> float:
    P = np.clip(np.asarray(P, float), EPS, 1)
    return float(-np.mean(np.log(P[np.arange(len(y)), y])))


def brier_1x2(P, y) -> float:
    P = np.asarray(P, float)
    Y = np.zeros_like(P)
    Y[np.arange(len(y)), y] = 1
    return float(np.mean(np.sum((P - Y) ** 2, axis=1)))


def rps_1x2(P, y) -> float:
    P = np.asarray(P, float)
    Y = np.zeros_like(P)
    Y[np.arange(len(y)), y] = 1
    return float(np.mean(np.sum((np.cumsum(P, 1)[:, :2] - np.cumsum(Y, 1)[:, :2]) ** 2, axis=1) / 2))


def logloss_bin(p, y) -> float:
    p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    y = np.asarray(y, float)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def ece(probs, ys, bins: int = 10) -> float:
    probs, ys = np.asarray(probs), np.asarray(ys)
    tot = 0.0
    for i in range(bins):
        lo, hi = i / bins, (i + 1) / bins
        m = (probs >= lo) & ((probs < hi) if i < bins - 1 else (probs <= hi))
        if m.any():
            tot += m.sum() * abs(probs[m].mean() - ys[m].mean())
    return float(tot / len(probs)) if len(probs) else float("nan")


class PostProcessor:
    """Aplica calibración y mezcla con mercado a un pronóstico ya calculado."""

    def __init__(self, params: dict | None):
        p = params or {}
        self.a1, self.b1 = p.get("cal_1x2", (1.0, 0.0))
        self.o25 = p.get("cal_over_2_5", (1.0, 0.0))
        self.btts = p.get("cal_btts", (1.0, 0.0))
        self.w = p.get("market_weight_1x2")  # None = sin mezcla
        self.w_o25 = p.get("market_weight_over_2_5")

    def one_x_two(self, p, market=None) -> list[float]:
        q = apply_1x2(p, self.a1, self.b1)
        if market is not None and self.w is not None:
            q = pool(q, market, self.w)
        return q

    def over_2_5(self, p, market=None) -> float:
        q = apply_platt(p, *self.o25)
        if market is not None and self.w_o25 is not None:
            q = pool_binary(q, market, self.w_o25)
        return q

    def btts_p(self, p) -> float:
        return apply_platt(p, *self.btts)
