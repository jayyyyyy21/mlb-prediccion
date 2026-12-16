"""Ajuste de los modelos del motor (todos con validación cronológica).

Componentes:
  * Tasa base por minuto de cada estadística: media con decaimiento exponencial + prior bayesiano
    (gamma-Poisson) hacia la tasa de la liga para su grupo de posición. Vida media y fuerza del prior
    se eligen por desviación de Poisson en los datos de entrenamiento.
  * Modelo de contexto por estadística: se compara (a) sin contexto, (b) GLM de Poisson regularizado,
    (c) XGBoost Poisson; se elige el de menor desviación en la partición cronológica final.
  * Sobredispersión (binomial negativa) y correlación entre estadísticas (cópula gaussiana)
    estimadas con residuos fuera de muestra.
  * Modelo de minutos (Ridge vs XGBoost, por MAE fuera de muestra) que depende del margen final,
    y bolsa de residuos empíricos por tramo de minutos (incluye salidas por faltas o lesión).
  * Modelo de margen del partido (pendiente sobre el margen esperado + ventaja de local).
"""
from __future__ import annotations

import logging
import pickle
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm, rankdata
from sklearn.linear_model import LinearRegression, PoissonRegressor, Ridge
from xgboost import XGBRegressor

from ..config import BASE_DIR
from .features import BASE_STATS, HALFLIVES

log = logging.getLogger(__name__)

MODEL_DIR = BASE_DIR / "data" / "models"
MODEL_DIR.mkdir(parents=True, exist_ok=True)

PRIOR_K_GRID = (100.0, 300.0, 900.0)
SPLIT_STATS = ("pts", "ast", "oreb", "dreb")

# Variables de contexto por estadística (nombre -> descripción para la interfaz)
COMMON_FEATS = {
    "f_pace": "Ritmo esperado del partido frente al ritmo habitual de su equipo",
    "f_home": "Condición de local",
    "f_split": "Diferencia histórica del jugador entre local y visitante",
    "f_b2b": "Partido en días consecutivos (back-to-back)",
    "f_rest": "Días de descanso",
    "f_travel": "Kilómetros de viaje desde el partido anterior",
    "f_tz": "Cambio de zona horaria",
    "f_alt": "Partido en altitud como visitante",
    "f_defpos": "Lo que permite la defensa rival a su posición",
    "f_form": "Forma reciente (últimos 5) frente a su tasa base",
    "f_vac": "Producción de compañeros ausentes",
    "f_ret": "Regreso de compañeros que venían ausentes",
    "f_back": "Primer partido tras ausencia",
}
SPECIFIC_FEATS = {
    "pts": {"f_opp": "Puntos por posesión que permite el rival", "f_zone": "Cruce por zonas de tiro (jugador × defensa)",
            "f_action": "Cruce por tipo de acción: penetración, corte, poste, rebote ofensivo, tiro tras bote",
            "f_vacfga": "Tiros vacantes por bajas"},
    "tpm": {"f_opp": "Triples anotados que permite el rival", "f_opp2": "Triples intentados que permite el rival",
            "f_zone": "Cruce en triples (recepción y tiro vs tras bote)"},
    "oreb": {"f_opp": "Rebote ofensivo que concede el rival"},
    "dreb": {"f_opp": "Fallos disponibles que genera la ofensiva rival"},
    "ast": {"f_opp": "Asistencias que permite el rival", "f_vacfga": "Tiros vacantes por bajas"},
    "stl": {"f_opp": "Pérdidas por posesión del rival"},
    "blk": {"f_opp": "Frecuencia de ataques al aro/pintura del rival"},
}


def feature_names(stat: str) -> list[str]:
    return list(COMMON_FEATS) + list(SPECIFIC_FEATS.get(stat, {}))


def feature_label(stat: str, f: str) -> str:
    return SPECIFIC_FEATS.get(stat, {}).get(f) or COMMON_FEATS.get(f, f)


def _log(x, lo=0.5, hi=2.0):
    return np.log(np.clip(np.asarray(x, dtype=float), lo, hi))


def base_rate(F: pd.DataFrame, stat: str, h: int, k: float) -> np.ndarray:
    return (F[f"S{h}_{stat}"].to_numpy() + k * F[f"lgpos_{stat}"].to_numpy()) / (F[f"S{h}_min"].to_numpy() + k)


def context_matrix(F: pd.DataFrame, stat: str, rate: np.ndarray) -> pd.DataFrame:
    home = F["home"].astype(bool).to_numpy()
    X = pd.DataFrame(index=F.index)
    X["f_pace"] = F["log_pace_ratio"].fillna(0).to_numpy()
    X["f_home"] = np.where(home, 0.5, -0.5)
    if stat in SPLIT_STATS:
        r = np.maximum(rate, 1e-6)
        hr = (F[f"S_h_{stat}"].to_numpy() + 300 * r) / (F["S_h_min"].to_numpy() + 300)
        ar = (F[f"S_a_{stat}"].to_numpy() + 300 * r) / (F["S_a_min"].to_numpy() + 300)
        X["f_split"] = np.log(np.maximum(hr, 1e-6) / np.maximum(ar, 1e-6)) * np.where(home, 0.5, -0.5)
    else:
        X["f_split"] = 0.0
    X["f_b2b"] = F["b2b"].fillna(0).to_numpy()
    X["f_rest"] = (F["rest_days"].fillna(2).clip(1, 4) - 2).to_numpy()
    X["f_travel"] = (F["travel_km"].fillna(0) / 1000).to_numpy()
    X["f_tz"] = F["tz_shift"].fillna(0).abs().to_numpy()
    X["f_alt"] = F["altitude_away"].fillna(0).to_numpy()
    X["f_defpos"] = _log(F[f"defpos_{stat}"].fillna(1))
    r5 = (F[f"L5_{stat}"].to_numpy() + 30 * rate) / (F["L5_minutes"].to_numpy() + 30)
    X["f_form"] = np.log(np.maximum(r5, 1e-6) / np.maximum(rate, 1e-6))
    vkey = {"pts": "pts", "tpm": "tpm", "oreb": "oreb", "dreb": "dreb", "ast": "ast", "stl": "minutes", "blk": "minutes"}[stat]
    X["f_vac"] = F[f"vac_{vkey}"].fillna(0).to_numpy()
    X["f_ret"] = F[f"ret_{vkey}"].fillna(0).to_numpy()
    X["f_back"] = (F["miss_streak"].fillna(0) >= 3).astype(float).to_numpy()
    if stat == "pts":
        X["f_opp"] = _log(F["op_def_pts"].fillna(1))
        X["f_zone"] = _log(F["match_zone"].fillna(1))
        X["f_action"] = _log(F["match_action"].fillna(1))
        X["f_vacfga"] = F["vac_fga"].fillna(0).to_numpy()
    elif stat == "tpm":
        X["f_opp"] = _log(F["op_def_tpm"].fillna(1))
        X["f_opp2"] = _log(F["op_def_tpa"].fillna(1))
        three_share = F["share_three_cs"].fillna(0) + F["share_three_pu"].fillna(0)
        rel3 = (F["share_three_cs"].fillna(0) * F.get("rel_three_cs", 1).fillna(1)
                + F["share_three_pu"].fillna(0) * F.get("rel_three_pu", 1).fillna(1)) / np.maximum(three_share, 1e-6)
        X["f_zone"] = np.where(three_share > 0.05, _log(rel3), 0.0)
    elif stat == "oreb":
        X["f_opp"] = _log(F["op_def_oreb"].fillna(1))
    elif stat == "dreb":
        X["f_opp"] = _log(F["op_off_dreb_avail"].fillna(1))
    elif stat == "ast":
        X["f_opp"] = _log(F["op_def_ast"].fillna(1))
        X["f_vacfga"] = F["vac_fga"].fillna(0).to_numpy()
    elif stat == "stl":
        X["f_opp"] = _log(F["op_off_tov"].fillna(1))
    elif stat == "blk":
        X["f_opp"] = _log(F["op_rim_rate"].fillna(1))
    return X[feature_names(stat)].fillna(0)


def poisson_deviance(y, mu) -> float:
    y = np.asarray(y, float)
    mu = np.maximum(np.asarray(mu, float), 1e-9)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.where(y > 0, y * np.log(y / mu), 0.0)
    return float(np.mean(2 * (t - (y - mu))))


@dataclass
class StatModel:
    stat: str
    halflife: int
    prior_k: float
    chosen: str  # base | glm | xgb
    glm: PoissonRegressor | None
    xgb: XGBRegressor | None
    dispersion: float  # r de la binomial negativa (var = mu + mu^2 / r)
    scores: dict
    coefficients: dict
    n_train: int

    def rate(self, F: pd.DataFrame) -> np.ndarray:
        return base_rate(F, self.stat, self.halflife, self.prior_k)

    def multiplier(self, F: pd.DataFrame, rate: np.ndarray | None = None, X: pd.DataFrame | None = None) -> np.ndarray:
        if rate is None:
            rate = self.rate(F)
        if X is None:
            X = context_matrix(F, self.stat, rate)
        if self.chosen == "glm" and self.glm is not None:
            m = self.glm.predict(X.to_numpy())
        elif self.chosen == "xgb" and self.xgb is not None:
            m = self.xgb.predict(X.to_numpy(), base_margin=np.zeros(len(X)))
        else:
            m = np.ones(len(X))
        return np.clip(m, 0.4, 2.5)


@dataclass
class MinutesModel:
    chosen: str
    ridge: Ridge | None
    xgb: XGBRegressor | None
    feats: list[str]
    resid_bins: np.ndarray
    resid_pool: list[np.ndarray]
    foul_pool: list[np.ndarray]
    scores: dict
    coefficients: dict
    blow_start: float = 10.0

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        if self.chosen == "xgb" and self.xgb is not None:
            return self.xgb.predict(X[self.feats].to_numpy())
        return self.ridge.predict(X[self.feats].to_numpy())


@dataclass
class MarginModel:
    slope: float
    hca: float
    sd: float
    p_ot_close: float  # P(prórroga | |margen simulado| < 3)


@dataclass
class EngineModels:
    trained_through: str
    stats: dict[str, StatModel]
    minutes: MinutesModel
    margin: MarginModel
    corr: np.ndarray  # correlación (cópula) entre BASE_STATS
    meta: dict = field(default_factory=dict)

    def save(self, path: Path | None = None) -> Path:
        path = path or MODEL_DIR / f"engine_{self.trained_through}.pkl"
        with open(path, "wb") as f:
            pickle.dump(self, f)
        latest = MODEL_DIR / "engine_latest.pkl"
        with open(latest, "wb") as f:
            pickle.dump(self, f)
        return path

    @staticmethod
    def load(path: Path | None = None) -> "EngineModels | None":
        path = path or MODEL_DIR / "engine_latest.pkl"
        if not path.exists():
            return None
        with open(path, "rb") as f:
            return pickle.load(f)


# ------------------------------------------------------------------------------------------
def training_rows(F: pd.DataFrame, before: pd.Timestamp) -> pd.DataFrame:
    m = (
        F["played"]
        & ~F["synthetic"].astype(bool)
        & (F["start_time"] < before)
        & (F["n_prev_games"] >= 3)
        & F["season_type"].isin([2, 3])
        & F["minutes"].notna()
    )
    return F.loc[m].copy()


def _chrono_split(T: pd.DataFrame, frac: float = 0.2):
    cut = T["start_time"].quantile(1 - frac)
    return T[T["start_time"] < cut], T[T["start_time"] >= cut]


def fit_stat_model(T: pd.DataFrame, stat: str) -> tuple[StatModel, np.ndarray, pd.DataFrame]:
    y = T[stat].to_numpy(float)
    mins = T["minutes"].to_numpy(float)
    # 1) tasa base: vida media y prior
    best = None
    for h in HALFLIVES:
        for k in PRIOR_K_GRID:
            mu = base_rate(T, stat, h, k) * mins
            d = poisson_deviance(y, mu)
            if best is None or d < best[0]:
                best = (d, h, k)
    _, h, k = best
    rate = base_rate(T, stat, h, k)
    X = context_matrix(T, stat, rate)
    expo = np.maximum(rate * mins, 1e-6)
    tr, te = _chrono_split(T)
    itr, ite = T.index.isin(tr.index), T.index.isin(te.index)

    glm = PoissonRegressor(alpha=1e-3, max_iter=500)
    glm.fit(X[itr].to_numpy(), y[itr] / expo[itr], sample_weight=expo[itr])
    xgb = XGBRegressor(
        objective="count:poisson", n_estimators=250, max_depth=3, learning_rate=0.05, min_child_weight=60,
        subsample=0.8, colsample_bytree=0.8, reg_lambda=5.0, n_jobs=4, max_delta_step=0.7,
    )
    xgb.fit(X[itr].to_numpy(), y[itr], base_margin=np.log(expo[itr]))
    mu_base = expo[ite]
    mu_glm = expo[ite] * glm.predict(X[ite].to_numpy())
    mu_xgb = xgb.predict(X[ite].to_numpy(), base_margin=np.log(expo[ite]))
    scores = {
        "base": poisson_deviance(y[ite], mu_base),
        "glm": poisson_deviance(y[ite], mu_glm),
        "xgb": poisson_deviance(y[ite], mu_xgb),
        "n_holdout": int(ite.sum()),
        "halflife": h,
        "prior_k": k,
    }
    chosen = min(("base", "glm", "xgb"), key=lambda m: scores[m])
    mu_hold = {"base": mu_base, "glm": mu_glm, "xgb": mu_xgb}[chosen]
    # Sobredispersión con residuos fuera de muestra (momentos): var = mu + mu^2/r
    yh = y[ite]
    inv_r = np.sum((yh - mu_hold) ** 2 - mu_hold) / max(np.sum(mu_hold**2), 1e-9)
    r = float(1 / max(inv_r, 1e-3))
    r = min(r, 1000.0)
    # Reajuste final con todos los datos
    glm_f = PoissonRegressor(alpha=1e-3, max_iter=500)
    glm_f.fit(X.to_numpy(), y / expo, sample_weight=expo)
    xgb_f = None
    if chosen == "xgb":
        xgb_f = XGBRegressor(**xgb.get_params())
        xgb_f.fit(X.to_numpy(), y, base_margin=np.log(expo))
    coefs = {f: float(c) for f, c in zip(X.columns, glm_f.coef_)}
    coefs["_intercept"] = float(glm_f.intercept_)
    model = StatModel(
        stat=stat, halflife=h, prior_k=k, chosen=chosen, glm=glm_f, xgb=xgb_f, dispersion=r,
        scores=scores, coefficients=coefs, n_train=len(T),
    )
    # residuos estandarizados fuera de muestra (para la cópula)
    std_res = (yh - mu_hold) / np.sqrt(mu_hold + mu_hold**2 / r)
    resid = pd.Series(std_res, index=T.index[ite])
    return model, resid, te


MIN_FEATS = ["min_ew5", "min_ew15", "starter_ew", "played_share10", "back", "log_miss", "vac_minutes",
             "vac_min_samepos", "ret_minutes", "b2b", "rest", "blow", "blow_x_min", "ot", "ot_x_min"]


def minutes_matrix(F: pd.DataFrame, abs_margin: np.ndarray | float, ot: np.ndarray | float, blow_start=10.0) -> pd.DataFrame:
    X = pd.DataFrame(index=F.index)
    X["min_ew5"] = F["min_ew5"].fillna(0).to_numpy()
    X["min_ew15"] = F["min_ew15"].fillna(0).to_numpy()
    X["starter_ew"] = F["starter_ew"].fillna(0).to_numpy()
    X["played_share10"] = F["played_share10"].fillna(0).to_numpy()
    X["back"] = (F["miss_streak"].fillna(0) >= 3).astype(float).to_numpy()
    X["log_miss"] = np.log1p(F["miss_streak"].fillna(0)).to_numpy()
    X["vac_minutes"] = F["vac_minutes"].fillna(0).to_numpy()
    X["vac_min_samepos"] = F["vac_min_samepos"].fillna(0).to_numpy()
    X["ret_minutes"] = F["ret_minutes"].fillna(0).to_numpy()
    X["b2b"] = F["b2b"].fillna(0).to_numpy()
    X["rest"] = F["rest_days"].fillna(2).clip(1, 4).to_numpy()
    blow = np.maximum(0, np.asarray(abs_margin, float) - blow_start)
    X["blow"] = blow
    X["blow_x_min"] = blow * X["min_ew15"].to_numpy() / 36
    X["ot"] = ot
    X["ot_x_min"] = np.asarray(ot, float) * X["min_ew15"].to_numpy() / 36
    return X


def fit_minutes_model(T: pd.DataFrame) -> MinutesModel:
    T = T[T["actual_margin"].notna()]
    ot = (T["periods"].fillna(4) - 4).clip(lower=0).to_numpy() if "periods" in T else np.zeros(len(T))
    X = minutes_matrix(T, T["actual_margin"].abs().to_numpy(), ot)
    y = T["minutes"].to_numpy(float)
    tr, te = _chrono_split(T)
    itr, ite = T.index.isin(tr.index), T.index.isin(te.index)
    ridge = Ridge(alpha=1.0).fit(X[itr].to_numpy(), y[itr])
    xgb = XGBRegressor(n_estimators=300, max_depth=4, learning_rate=0.05, min_child_weight=40, subsample=0.8,
                       colsample_bytree=0.9, n_jobs=4)
    xgb.fit(X[itr].to_numpy(), y[itr])
    p_r = ridge.predict(X[ite].to_numpy())
    p_x = xgb.predict(X[ite].to_numpy())
    scores = {"ridge_mae": float(np.mean(np.abs(y[ite] - p_r))), "xgb_mae": float(np.mean(np.abs(y[ite] - p_x))),
              "n_holdout": int(ite.sum())}
    chosen = "xgb" if scores["xgb_mae"] < scores["ridge_mae"] else "ridge"
    pred_hold = p_x if chosen == "xgb" else p_r
    resid = y[ite] - pred_hold
    fouls = (T.loc[ite, "pf"].to_numpy() >= 5)
    bins = np.array([0, 10, 16, 22, 27, 31, 35, 60])
    idx = np.clip(np.digitize(pred_hold, bins) - 1, 0, len(bins) - 2)
    pool = [resid[idx == i] if (idx == i).sum() > 30 else resid for i in range(len(bins) - 1)]
    fpool = [fouls[idx == i] if (idx == i).sum() > 30 else fouls for i in range(len(bins) - 1)]
    ridge_f = Ridge(alpha=1.0).fit(X.to_numpy(), y)
    xgb_f = None
    if chosen == "xgb":
        xgb_f = XGBRegressor(**xgb.get_params()).fit(X.to_numpy(), y)
    coefs = {f: float(c) for f, c in zip(MIN_FEATS, ridge_f.coef_)}
    return MinutesModel(chosen=chosen, ridge=ridge_f, xgb=xgb_f, feats=MIN_FEATS, resid_bins=bins,
                        resid_pool=pool, foul_pool=fpool, scores=scores, coefficients=coefs)


def fit_margin_model(F: pd.DataFrame, before: pd.Timestamp) -> MarginModel:
    g = F[(~F["synthetic"].astype(bool)) & F["played"] & (F["start_time"] < before) & F["home"].astype(bool)]
    g = g.drop_duplicates("game_id")
    g = g[g["actual_margin"].notna() & g["exp_margin_raw"].notna()]
    lr = LinearRegression().fit(g[["exp_margin_raw"]].to_numpy(), g["actual_margin"].to_numpy())
    res = g["actual_margin"].to_numpy() - lr.predict(g[["exp_margin_raw"]].to_numpy())
    ot = (g["periods"].fillna(4) > 4) if "periods" in g else pd.Series(False, index=g.index)
    # P(OT | margen al final del tiempo reglamentario ~ 0) aproximada con la frecuencia de prórrogas
    # entre los partidos que el modelo considera "cerrados" (|margen simulado| < 3).
    sim_close = np.mean(np.abs(lr.predict(g[["exp_margin_raw"]].to_numpy())[:, None] + np.random.default_rng(0).choice(res, (len(g), 50))) < 3)
    p_ot_close = float(min(0.9, ot.mean() / max(sim_close, 1e-3))) if len(g) else 0.0
    return MarginModel(slope=float(lr.coef_[0]), hca=float(lr.intercept_), sd=float(np.std(res)), p_ot_close=p_ot_close)


def fit_engine(F: pd.DataFrame, before: pd.Timestamp, label: str | None = None) -> EngineModels:
    T = training_rows(F, before)
    if len(T) < 2000:
        raise ValueError(f"Datos insuficientes para entrenar ({len(T)} filas)")
    stats, resids = {}, {}
    for st in BASE_STATS:
        m, r, _ = fit_stat_model(T, st)
        stats[st] = m
        resids[st] = r
        log.info("modelo %s: %s %s", st, m.chosen, m.scores)
    R = pd.DataFrame(resids).dropna()
    # Cópula gaussiana: correlación de rangos normalizados
    Z = np.column_stack([norm.ppf((rankdata(R[c]) - 0.5) / len(R)) for c in BASE_STATS])
    corr = np.corrcoef(Z, rowvar=False)
    # asegurar definida positiva
    w, V = np.linalg.eigh(corr)
    corr = V @ np.diag(np.maximum(w, 1e-4)) @ V.T
    d = np.sqrt(np.diag(corr))
    corr = corr / np.outer(d, d)
    mins = fit_minutes_model(T)
    margin = fit_margin_model(F, before)
    return EngineModels(
        trained_through=label or str(pd.Timestamp(before).date()), stats=stats, minutes=mins, margin=margin, corr=corr,
        meta={"n_train": len(T), "first": str(T["start_time"].min().date()), "last": str(T["start_time"].max().date())},
    )
