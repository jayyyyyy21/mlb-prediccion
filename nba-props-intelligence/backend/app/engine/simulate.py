"""Simulación Monte Carlo conjunta por jugador y partido.

Por cada simulación:
  1. Margen final del partido ~ Normal(margen esperado, sd estimada)  (+ prórroga si el partido acaba cerrado)
  2. Minutos = modelo de minutos condicionado a |margen| y prórroga + residuo empírico (bolsa fuera de muestra,
     que incluye salidas tempranas por faltas o lesión).
  3. Para cada estadística base: conteo ~ Poisson(tasa × contexto × minutos × G), donde G ~ Gamma(r, 1/r)
     y los G de las 7 estadísticas están correlacionados mediante una cópula gaussiana
     (=> marginales binomiales negativas con correlación entre puntos, rebotes, asistencias...).
  4. Combinadas, dobles-dobles y triples-dobles se calculan sobre los mismos sorteos (no se asume independencia).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.stats import gamma as gamma_dist
from scipy.stats import norm

from .features import BASE_STATS
from .models import EngineModels, context_matrix, minutes_matrix

COMBOS = {
    "reb": ("oreb", "dreb"),
    "pra": ("pts", "oreb", "dreb", "ast"),
    "pr": ("pts", "oreb", "dreb"),
    "pa": ("pts", "ast"),
    "ra": ("oreb", "dreb", "ast"),
}
ALL_STATS = BASE_STATS + list(COMBOS) + ["dd", "td"]

STAT_LABELS = {
    "pts": "Puntos", "reb": "Rebotes", "ast": "Asistencias", "blk": "Tapones", "stl": "Robos",
    "tpm": "Triples anotados", "oreb": "Rebotes ofensivos", "dreb": "Rebotes defensivos",
    "pra": "Puntos + rebotes + asistencias", "pr": "Puntos + rebotes", "pa": "Puntos + asistencias",
    "ra": "Rebotes + asistencias", "dd": "Doble-doble", "td": "Triple-doble",
}
STAT_SHORT = {
    "pts": "puntos", "reb": "rebotes", "ast": "asistencias", "blk": "tapones", "stl": "robos", "tpm": "triples",
    "oreb": "reb. ofensivos", "dreb": "reb. defensivos", "pra": "PTS+REB+AST", "pr": "PTS+REB", "pa": "PTS+AST",
    "ra": "REB+AST", "dd": "doble-doble", "td": "triple-doble",
}

LADDERS = {
    "pts": [8, 10, 12, 15, 18, 20, 22, 25, 28, 30, 33, 35, 40, 45],
    "reb": [3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
    "ast": [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],
    "stl": [1, 2, 3],
    "blk": [1, 2, 3, 4],
    "tpm": [1, 2, 3, 4, 5, 6, 7],
    "oreb": [1, 2, 3, 4, 5],
    "dreb": [3, 4, 5, 6, 7, 8, 9, 10, 11],
    "pra": [15, 18, 20, 22, 25, 28, 30, 33, 35, 38, 40, 45, 50, 55],
    "pr": [12, 15, 18, 20, 22, 25, 28, 30, 35, 40, 45],
    "pa": [12, 15, 18, 20, 22, 25, 28, 30, 35, 40],
    "ra": [5, 6, 7, 8, 10, 12, 14, 16, 18],
    "dd": [1],
    "td": [1],
}

MIN_GRID = np.arange(0, 51, 1.0)


@dataclass
class Prepared:
    """Cantidades deterministas por fila, calculadas de forma vectorizada."""

    rows: pd.DataFrame
    rate: dict[str, np.ndarray]
    mult: dict[str, np.ndarray]
    X: dict[str, pd.DataFrame]
    mu_margin: np.ndarray
    m0: np.ndarray  # (filas, rejilla) minutos esperados sin prórroga por |margen|
    m1: np.ndarray  # con prórroga


def prepare(E: EngineModels, rows: pd.DataFrame) -> Prepared:
    rows = rows.reset_index(drop=True)
    rate, mult, X = {}, {}, {}
    for st in BASE_STATS:
        sm = E.stats[st]
        r = sm.rate(rows)
        x = context_matrix(rows, st, r)
        rate[st], X[st] = r, x
        mult[st] = sm.multiplier(rows, r, x)
    sign = np.where(rows["home"].astype(bool).to_numpy(), 1.0, -1.0)
    mu_m = E.margin.slope * rows["exp_margin_raw"].fillna(0).to_numpy() + sign * E.margin.hca
    n, g = len(rows), len(MIN_GRID)
    rep = rows.loc[np.repeat(np.arange(n), g)].reset_index(drop=True)
    am = np.tile(MIN_GRID, n)
    m0 = E.minutes.predict(minutes_matrix(rep, am, np.zeros(n * g))).reshape(n, g)
    m1 = E.minutes.predict(minutes_matrix(rep, am, np.ones(n * g))).reshape(n, g)
    return Prepared(rows, rate, mult, X, mu_m, m0, m1)


def neutral_multipliers(E: EngineModels, P: Prepared, i: int, feats: list[str]) -> dict[str, float]:
    """Multiplicadores de contexto de la fila i con las variables `feats` puestas en su valor neutro (0)."""
    out = {}
    for st in BASE_STATS:
        x = P.X[st].iloc[[i]].copy()
        cols = [f for f in feats if f in x.columns]
        if not cols:
            out[st] = float(P.mult[st][i])
            continue
        x[cols] = 0.0
        out[st] = float(E.stats[st].multiplier(P.rows.iloc[[i]], P.rate[st][[i]], x)[0])
    return out


@dataclass
class SimResult:
    samples: dict[str, np.ndarray]
    minutes: np.ndarray
    margin: np.ndarray
    foul_flag: np.ndarray
    ot: np.ndarray
    proj_minutes: float
    mu_margin: float
    mults: dict[str, float]
    rates: dict[str, float]


def simulate(
    E: EngineModels,
    P: Prepared,
    i: int,
    n: int,
    seed: int,
    mult_override: dict[str, float] | None = None,
    minutes_cap: float | None = None,
) -> SimResult:
    rng = np.random.default_rng(seed)
    mu_m = float(P.mu_margin[i])
    margin = rng.normal(mu_m, E.margin.sd, n)
    ot = ((np.abs(margin) < 3) & (rng.random(n) < E.margin.p_ot_close)).astype(float)
    am = np.clip(np.abs(margin), 0, 50)
    base_min = np.where(ot > 0, np.interp(am, MIN_GRID, P.m1[i]), np.interp(am, MIN_GRID, P.m0[i]))
    proj_minutes = float(np.mean(np.interp(am, MIN_GRID, P.m0[i])))
    bins = E.minutes.resid_bins
    b = int(np.clip(np.digitize(proj_minutes, bins) - 1, 0, len(bins) - 2))
    pool, fpool = E.minutes.resid_pool[b], E.minutes.foul_pool[b]
    pick = rng.integers(0, len(pool), n)
    minutes = np.clip(base_min + pool[pick], 0, 48 + 5 * ot)
    if minutes_cap is not None:
        minutes = np.minimum(minutes, minutes_cap)
    foul_flag = fpool[pick].astype(bool)
    L = np.linalg.cholesky(E.corr)
    Z = rng.standard_normal((n, len(BASE_STATS))) @ L.T
    U = np.clip(norm.cdf(Z), 1e-12, 1 - 1e-12)
    samples: dict[str, np.ndarray] = {}
    mults, rates = {}, {}
    for j, st in enumerate(BASE_STATS):
        rate = float(P.rate[st][i])
        mult = float(mult_override[st]) if mult_override and st in mult_override else float(P.mult[st][i])
        mults[st], rates[st] = mult, rate
        r = E.stats[st].dispersion
        G = gamma_dist.ppf(U[:, j], a=r, scale=1.0 / r)
        samples[st] = rng.poisson(rate * mult * minutes * G)
    samples["pts"] = np.maximum(samples["pts"], 3 * samples["tpm"])
    for c, parts in COMBOS.items():
        samples[c] = sum(samples[p] for p in parts)
    cats = np.column_stack([samples["pts"], samples["reb"], samples["ast"], samples["stl"], samples["blk"]])
    tens = (cats >= 10).sum(axis=1)
    samples["dd"] = (tens >= 2).astype(int)
    samples["td"] = (tens >= 3).astype(int)
    return SimResult(samples, minutes, margin, foul_flag, ot, proj_minutes, mu_m, mults, rates)


def ladder_probs(samples: dict[str, np.ndarray]) -> dict[str, dict[float, float]]:
    return {st: {k: float(np.mean(samples[st] >= k)) for k in LADDERS[st]} for st in ALL_STATS}
