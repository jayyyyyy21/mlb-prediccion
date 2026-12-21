"""Banco de modelos, combinación y evaluación fuera de muestra (versión 2).

Todo es walk-forward: para evaluar la temporada S cada modelo se entrena con
temporadas anteriores a S. Las decisiones (qué modelos combinar, sus pesos,
la calibración y la mezcla con el mercado) se toman SOLO con las temporadas de
validación; las de prueba no intervienen en ninguna decisión.

Modelos:
* original   – Ridge con las 17 variables de la versión 1 (referencia).
* ridge_v2   – Ridge con variables ampliadas (bajas, cruces tácticos, equipos especiales).
* bayes      – Regresión bayesiana (BayesianRidge) con las mismas variables.
* xgb, lgbm  – Gradient boosting (XGBoost, LightGBM), capturan no linealidades.
* elo        – Elo con margen de victoria, ventaja de local y regresión entre temporadas.
* logit      – Regresión logística (probabilística) sobre diferencias de variables.
* mercado    – Consenso de mercado sin margen (líneas de cierre de nflverse).
* deportivo  – Combinación de modelos deportivos elegida por selección hacia adelante.
* combinado  – Regresión logística sobre [deportivo, mercado], ajustada en validación.
"""
from __future__ import annotations

import math
import pickle
import warnings

import numpy as np
import pandas as pd

from .model import FEATURES, PointsModel
from .v2features import UPSET_SIGNALS, V2_FEATURES

warnings.filterwarnings("ignore")

SD_GRID = (0.75, 0.8, 0.85, 0.9, 0.95, 1.0, 1.1)
POINT_MODELS = ("original", "ridge_inj", "ridge_v2", "bayes", "xgb", "lgbm")
# Signo esperado de cada variable de bajas: las propias restan puntos, las del rival suman.
INJ_SIGN = {"f_inj_ol": -1, "f_inj_ol_starters2": -1, "f_inj_skill_usage": -1, "f_inj_skill_snaps": -1,
            "f_inj_opp_front": 1, "f_inj_opp_pressure": 1, "f_inj_opp_secondary": 1, "f_inj_opp_coverage": 1}


def norm_cdf(x):
    return 0.5 * (1 + np.vectorize(math.erf)(np.asarray(x) / math.sqrt(2)))


def logit(p):
    p = np.clip(np.asarray(p, float), 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


# ----------------------------------------------------------------------- modelos de puntos
class SkModel:
    """Envuelve un regresor de scikit-learn/XGBoost/LightGBM con imputación y escalado."""

    def __init__(self, kind: str, features: list[str]) -> None:
        self.kind, self.features = kind, features

    def fit(self, X: pd.DataFrame, y: np.ndarray, weeks: np.ndarray, game_ids: np.ndarray) -> "SkModel":
        A = X[self.features].to_numpy(float)
        self.mean = np.nanmean(A, axis=0)
        self.scale = np.nanstd(A, axis=0)
        self.scale[~np.isfinite(self.scale) | (self.scale == 0)] = 1.0
        self.mean[~np.isfinite(self.mean)] = 0.0
        Z = self._prep(A, impute=self.kind in ("bayes",))
        if self.kind == "bayes":
            from sklearn.linear_model import BayesianRidge
            self.m = BayesianRidge()
        elif self.kind == "xgb":
            from xgboost import XGBRegressor
            self.m = XGBRegressor(n_estimators=350, max_depth=3, learning_rate=0.03, subsample=0.8,
                                  colsample_bytree=0.8, min_child_weight=25, reg_lambda=5.0, verbosity=0)
        elif self.kind == "lgbm":
            from lightgbm import LGBMRegressor
            self.m = LGBMRegressor(n_estimators=350, max_depth=3, num_leaves=7, learning_rate=0.03, subsample=0.8,
                                   subsample_freq=1, colsample_bytree=0.8, min_child_samples=40, reg_lambda=5.0,
                                   verbose=-1)
        self.m.fit(Z, y)
        resid = y - self.m.predict(Z)
        self.resid_sd = float(np.std(resid))
        wk = np.minimum(weeks, 6)
        self.sd_by_week = {int(w): float(np.std(resid[wk == w])) for w in np.unique(wk)}
        r = pd.DataFrame({"g": game_ids, "r": resid}).groupby("g")["r"].agg(list)
        pairs = np.array([v for v in r if len(v) == 2])
        self.resid_corr = float(np.corrcoef(pairs[:, 0], pairs[:, 1])[0, 1]) if len(pairs) > 10 else 0.0
        return self

    def _prep(self, A, impute=True):
        Z = (A - self.mean) / self.scale
        if impute:
            Z = np.where(np.isfinite(Z), Z, 0.0)
        return Z

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        return self.m.predict(self._prep(X[self.features].to_numpy(float), impute=self.kind in ("bayes",)))

    def sd_for_week(self, week: int) -> float:
        return self.sd_by_week.get(min(int(week), 6), self.resid_sd)


class RidgeV2:
    """Ridge con variables ampliadas. QB contra blitz sólo existe desde 2022: sin dato = 0 (neutral)."""

    def __init__(self, train: pd.DataFrame, ridge: float) -> None:
        t = self._fill(train)
        self.pm = PointsModel.fit(t, t["pts"].to_numpy(float), ridge, t["game_id"].to_numpy(), t["week"].to_numpy(),
                                  features=V2_FEATURES)
        self.resid_corr, self.features = self.pm.resid_corr, V2_FEATURES

    @staticmethod
    def _fill(X):
        return X.assign(f_x_blitz=X["f_x_blitz"].fillna(0.0)) if "f_x_blitz" in X else X

    def predict(self, X):
        return self.pm.predict(self._fill(X))

    def sd_for_week(self, week):
        return self.pm.sd_for_week(week)

    def contributions(self, row: dict) -> dict:
        r = dict(row)
        if r.get("f_x_blitz") is None or not np.isfinite(r.get("f_x_blitz", np.nan)):
            r["f_x_blitz"] = 0.0
        return self.pm.contributions(r)


class RidgeInj:
    """Modelo deportivo v2: Ridge original + impacto individual de las bajas.

    Los puntos por unidad de cada tipo de baja se estiman sobre los residuos del
    modelo original con signos restringidos (una baja propia nunca suma puntos),
    para evitar coeficientes con el signo contrario por ruido.
    """

    def __init__(self, train: pd.DataFrame, ridge: float) -> None:
        from sklearn.linear_model import LinearRegression
        self.pm = PointsModel.fit(train, train["pts"].to_numpy(float), ridge, train["game_id"].to_numpy(),
                                  train["week"].to_numpy(), features=FEATURES)
        r = train["pts"].to_numpy(float) - self.pm.predict(train)
        X = self._x(train)
        ok = np.isfinite(X).all(axis=1)
        lr = LinearRegression(positive=True).fit(X[ok], r[ok])
        self.inj_coef = {f: float(c * INJ_SIGN[f]) for f, c in zip(INJ_SIGN, lr.coef_)}
        self.resid_corr, self.features = self.pm.resid_corr, FEATURES

    @staticmethod
    def _x(X: pd.DataFrame) -> np.ndarray:
        return np.column_stack([X[f].fillna(0.0).to_numpy(float) * INJ_SIGN[f] for f in INJ_SIGN])

    def injury_points(self, X: pd.DataFrame) -> np.ndarray:
        return np.column_stack([X[f].fillna(0.0).to_numpy(float) for f in INJ_SIGN]) @ np.array(list(self.inj_coef.values()))

    def predict(self, X):
        return self.pm.predict(X) + self.injury_points(X)

    def sd_for_week(self, week):
        return self.pm.sd_for_week(week)


def fit_point_model(name: str, train: pd.DataFrame, ridge: float):
    y, w, g = train["pts"].to_numpy(float), train["week"].to_numpy(), train["game_id"].to_numpy()
    if name == "original":
        return PointsModel.fit(train, y, ridge, g, w, features=FEATURES)
    if name == "ridge_v2":
        return RidgeV2(train, ridge)
    if name == "ridge_inj":
        return RidgeInj(train, ridge)
    return SkModel(name, V2_FEATURES).fit(train, y, w, g)


def pair_games(feat: pd.DataFrame, pred: np.ndarray) -> pd.DataFrame:
    """Una fila por partido: A = local (o primero en sede neutral), B = visitante."""
    f = feat[["game_id", "season", "week", "game_type", "team", "opp", "loc", "pts", "pace"]].copy()
    f["pred"] = pred
    f = f.sort_values(["game_id", "loc"], ascending=[True, False])
    a = f.groupby("game_id").head(1).set_index("game_id")
    b = f.groupby("game_id").tail(1).set_index("game_id")
    g = a.join(b[["team", "pts", "pred"]], rsuffix="_b")
    g = g[g["team"] != g["team_b"]]
    return g.rename(columns={"team": "team_a", "pts": "pts_a", "pred": "pred_a"}).reset_index()


def point_probs(g: pd.DataFrame, model, sd_scale: float) -> np.ndarray:
    sd = np.array([model.sd_for_week(w) for w in g["week"]]) * sd_scale
    msd = np.sqrt(2 * sd ** 2 * (1 - model.resid_corr))
    return norm_cdf((g["pred_a"] - g["pred_b"]) / msd)


# ----------------------------------------------------------------------- Elo
class Elo:
    def __init__(self, k: float = 20.0, hfa: float = 48.0, carry: float = 2 / 3) -> None:
        self.k, self.hfa, self.carry = k, hfa, carry
        self.r: dict[str, float] = {}
        self.season = None

    def _new_season(self, season):
        if self.season is not None and season != self.season:
            self.r = {t: 1505 + self.carry * (v - 1505) for t, v in self.r.items()}
        self.season = season

    def prob(self, home, away, neutral=False):
        d = self.r.get(home, 1505) - self.r.get(away, 1505) + (0 if neutral else self.hfa)
        return 1 / (1 + 10 ** (-d / 400)), d

    def update(self, home, away, neutral, margin):
        p, d = self.prob(home, away, neutral)
        res = 1.0 if margin > 0 else (0.0 if margin < 0 else 0.5)
        mult = math.log(abs(margin) + 1) * 2.2 / ((d if res == 1 else -d) * 0.001 + 2.2) if margin != 0 else 1.0
        delta = self.k * mult * (res - p)
        self.r[home] = self.r.get(home, 1505) + delta
        self.r[away] = self.r.get(away, 1505) - delta


def elo_walk(schedule: pd.DataFrame, k: float, hfa: float) -> tuple[dict[str, float], Elo]:
    """Probabilidad Elo previa a cada partido (game_id -> P(local))."""
    s = schedule[schedule["home_score"].notna()].sort_values(["season", "week", "gameday"])
    e = Elo(k, hfa)
    out = {}
    for r in s.itertuples(index=False):
        e._new_season(r.season)
        neutral = r.location == "Neutral"
        out[r.game_id], _ = e.prob(r.home_team, r.away_team, neutral)
        e.update(r.home_team, r.away_team, neutral, r.home_score - r.away_score)
    return out, e


# ----------------------------------------------------------------------- logística sobre diferencias
def diff_frame(feat: pd.DataFrame, games: pd.DataFrame, features: list[str]) -> pd.DataFrame:
    a = feat.set_index(["game_id", "team"])[features]
    A = a.reindex(list(zip(games["game_id"], games["team_a"]))).to_numpy(float)
    B = a.reindex(list(zip(games["game_id"], games["team_b"]))).to_numpy(float)
    return pd.DataFrame(A - B, columns=features)


# ----------------------------------------------------------------------- métricas
def metrics(p: np.ndarray, games: pd.DataFrame, pred_a=None, pred_b=None) -> dict:
    p = np.clip(np.asarray(p, float), 1e-4, 1 - 1e-4)
    res = np.where(games["pts_a"] > games["pts_b"], 1.0, np.where(games["pts_a"] < games["pts_b"], 0.0, 0.5))
    decided = res != 0.5
    out = {
        "games": int(len(games)),
        "accuracy": float(np.mean((p[decided] > 0.5) == (res[decided] == 1))),
        "brier": float(np.mean((p - res) ** 2)),
        "log_loss": float(-np.mean(res * np.log(p) + (1 - res) * np.log(1 - p))),
    }
    if pred_a is not None:
        err = np.concatenate([np.asarray(pred_a) - games["pts_a"], np.asarray(pred_b) - games["pts_b"]])
        out["mae_points"] = float(np.mean(np.abs(err)))
        out["rmse_points"] = float(np.sqrt(np.mean(err ** 2)))
        out["mae_margin"] = float(np.mean(np.abs((np.asarray(pred_a) - np.asarray(pred_b)) - (games["pts_a"] - games["pts_b"]))))
    # Sorpresas: gana el equipo al que el modelo NO favorecía.
    fav_home = p >= 0.5
    upset = np.where(decided, (res == 1) != fav_home, False)
    out["upset_rate"] = float(upset[decided].mean())
    return out


def calibration(p: np.ndarray, games: pd.DataFrame) -> list[dict]:
    res = np.where(games["pts_a"] > games["pts_b"], 1.0, np.where(games["pts_a"] < games["pts_b"], 0.0, 0.5))
    fav = np.where(p >= 0.5, p, 1 - p)
    win = np.where(p >= 0.5, res, 1 - res)
    out = []
    for lo, hi in ((0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 1.01)):
        m = (fav >= lo) & (fav < hi)
        if m.sum():
            out.append({"bin": f"{lo:.0%}-{min(hi, 1):.0%}", "n": int(m.sum()), "pred": float(fav[m].mean()), "obs": float(win[m].mean())})
    return out


def upset_metrics(flag: np.ndarray, upset: np.ndarray) -> dict:
    flag, upset = np.asarray(flag, bool), np.asarray(upset, bool)
    tp, fp = int((flag & upset).sum()), int((flag & ~upset).sum())
    fn, tn = int((~flag & upset).sum()), int((~flag & ~upset).sum())
    return {"alerts": int(flag.sum()), "upsets": int(upset.sum()),
            "recall": tp / (tp + fn) if tp + fn else None, "precision": tp / (tp + fp) if tp + fp else None,
            "false_alarm_rate": fp / (fp + tn) if fp + tn else None}


# ----------------------------------------------------------------------- selección de combinaciones
def forward_select(probs: dict[str, np.ndarray], y: np.ndarray, rounds: int = 25) -> dict[str, float]:
    """Selección hacia adelante con reemplazo (Caruana): sólo añade un modelo si mejora la log-loss."""
    def ll(p):
        p = np.clip(p, 1e-4, 1 - 1e-4)
        return -np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))
    names = list(probs)
    best = min(names, key=lambda n: ll(probs[n]))
    chosen = [best]
    cur = probs[best].copy(); cur_ll = ll(cur)
    for _ in range(rounds):
        cand = {n: (cur * len(chosen) + probs[n]) / (len(chosen) + 1) for n in names}
        n_best = min(cand, key=lambda n: ll(cand[n]))
        if ll(cand[n_best]) < cur_ll - 1e-5:
            chosen.append(n_best); cur = cand[n_best]; cur_ll = ll(cur)
        else:
            break
    w = pd.Series(chosen).value_counts(normalize=True)
    return {k: float(v) for k, v in w.items()}


def blend(probs: dict[str, np.ndarray], weights: dict[str, float]) -> np.ndarray:
    return sum(w * probs[n] for n, w in weights.items())


def evaluate(feat: pd.DataFrame, feat_retro: pd.DataFrame | None, schedule: pd.DataFrame, market_p: dict,
             val: list[int], test: list[int], ridge: float = 300.0, log=print) -> dict:
    """Evaluación completa. Devuelve métricas, decisiones y predicciones fuera de muestra."""
    from sklearn.linear_model import LogisticRegression
    seasons = val + test
    rows = []
    sd_choice = {}
    for s in seasons:
        train = feat[feat["season"] < s]
        cur = feat[feat["season"] == s]
        if cur.empty:
            continue
        base = None
        per = {}
        for name in POINT_MODELS:
            m = fit_point_model(name, train, ridge)
            g = pair_games(cur, m.predict(cur))
            per[name] = (m, g)
            base = g if base is None else base
        for name, (m, g) in per.items():
            g = g.set_index("game_id").reindex(base["game_id"]).reset_index()
            base[f"pred_a_{name}"], base[f"pred_b_{name}"] = g["pred_a"].to_numpy(), g["pred_b"].to_numpy()
            for sc in SD_GRID:
                base[f"p_{name}_{sc}"] = point_probs(g, m, sc)
        # logística sobre diferencias (entrenada con temporadas previas)
        tr_games = pair_games(train, np.zeros(len(train)))
        Xtr = diff_frame(train, tr_games, V2_FEATURES)
        ytr = (tr_games["pts_a"] > tr_games["pts_b"]).astype(int).to_numpy()
        keep = tr_games["pts_a"] != tr_games["pts_b"]
        mu = np.nanmean(Xtr.to_numpy(float)[keep.to_numpy()], axis=0); sd = np.nanstd(Xtr.to_numpy(float)[keep.to_numpy()], axis=0); sd[sd == 0] = 1
        def prep(X):
            Z = (X.to_numpy(float) - mu) / sd
            return np.where(np.isfinite(Z), Z, 0.0)
        lr = LogisticRegression(C=0.05, max_iter=2000).fit(prep(Xtr)[keep.to_numpy()], ytr[keep.to_numpy()])
        base["p_logit"] = lr.predict_proba(prep(diff_frame(cur, base, V2_FEATURES)))[:, 1]
        rows.append(base)
        log(f"temporada {s}: {len(base)} partidos")
    G = pd.concat(rows, ignore_index=True)
    # Elo: K y ventaja de local elegidos en validación
    elo_best, elo_ll = None, 1e9
    for k in (16, 20, 24, 30):
        for hfa in (30, 48, 60):
            pe, _ = elo_walk(schedule, k, hfa)
            p = G["game_id"].map(pe).to_numpy(float)
            v = G["season"].isin(val).to_numpy()
            mm = metrics(p[v], G[v])
            if mm["log_loss"] < elo_ll:
                elo_ll, elo_best = mm["log_loss"], (k, hfa)
    pe, _ = elo_walk(schedule, *elo_best)
    G["p_elo"] = G["game_id"].map(pe).to_numpy(float)
    G["p_market"] = G["game_id"].map(market_p).astype(float)
    # Dispersión (sd_scale) de cada modelo de puntos: elegida por log-loss en validación
    V = G["season"].isin(val).to_numpy(); T = G["season"].isin(test).to_numpy()
    for name in POINT_MODELS:
        sd_choice[name] = min(SD_GRID, key=lambda sc: metrics(G.loc[V, f"p_{name}_{sc}"], G[V])["log_loss"])
        G[f"p_{name}"] = G[f"p_{name}_{sd_choice[name]}"]
    sport_models = list(POINT_MODELS) + ["elo", "logit"]
    y = np.where(G["pts_a"] > G["pts_b"], 1.0, np.where(G["pts_a"] < G["pts_b"], 0.0, 0.5))
    # Combinación deportiva (sin el modelo original, que queda como referencia)
    cands = {n: G.loc[V, f"p_{n}"].to_numpy() for n in sport_models if n != "original"}
    weights = forward_select(cands, y[V])
    G["p_deportivo"] = blend({n: G[f"p_{n}"].to_numpy() for n in weights}, weights)
    # Puntos de la combinación: promedio de los modelos de puntos elegidos (o ridge_v2 si sólo hay Elo/logit)
    pw = {n: w for n, w in weights.items() if n in POINT_MODELS}
    if not pw:
        pw = {"ridge_v2": 1.0}
    tot = sum(pw.values())
    G["pred_a_deportivo"] = sum(w / tot * G[f"pred_a_{n}"] for n, w in pw.items())
    G["pred_b_deportivo"] = sum(w / tot * G[f"pred_b_{n}"] for n, w in pw.items())
    # Calibración (Platt) del modelo deportivo: validada con temporadas de validación (deja una fuera)
    def platt_fit(p, yy):
        m = (yy != 0.5)
        return LogisticRegression(C=1e6, max_iter=1000).fit(logit(p[m]).reshape(-1, 1), yy[m].astype(int))
    loo_gain = []
    for s in val:
        tr = V & (G["season"] != s).to_numpy(); te = (G["season"] == s).to_numpy()
        cal = platt_fit(G.loc[tr, "p_deportivo"].to_numpy(), y[tr])
        pc = cal.predict_proba(logit(G.loc[te, "p_deportivo"]).reshape(-1, 1))[:, 1]
        loo_gain.append(metrics(G.loc[te, "p_deportivo"], G[te])["log_loss"] - metrics(pc, G[te])["log_loss"])
    use_platt = float(np.mean(loo_gain)) > 0.0005
    platt = platt_fit(G.loc[V, "p_deportivo"].to_numpy(), y[V]) if use_platt else None
    G["p_deportivo_cal"] = platt.predict_proba(logit(G["p_deportivo"]).reshape(-1, 1))[:, 1] if platt else G["p_deportivo"]
    # Combinado deportivo (v2 = ridge_inj) + mercado: logística sobre logits, ajustada en validación
    has_mkt = G["p_market"].notna().to_numpy()
    mv = V & has_mkt & (y != 0.5)
    comb = LogisticRegression(C=1e6, max_iter=1000).fit(
        np.column_stack([logit(G.loc[mv, "p_ridge_inj"]), logit(G.loc[mv, "p_market"])]), y[mv].astype(int))
    Xc = np.column_stack([logit(G["p_ridge_inj"]), logit(G["p_market"].fillna(G["p_ridge_inj"]))])
    G["p_combinado"] = np.where(has_mkt, comb.predict_proba(Xc)[:, 1], G["p_ridge_inj"])
    # Evaluación en prueba sobre EXACTAMENTE los mismos partidos (con línea de mercado)
    same = T & has_mkt
    table = {}
    labels = {"original": "Modelo original (v1)", "ridge_inj": "Modelo deportivo v2 (original + bajas individuales)",
              "ridge_v2": "Ridge ampliado (bajas + cruces + equipos especiales)", "bayes": "Bayesiano",
              "xgb": "XGBoost", "lgbm": "LightGBM", "elo": "Elo", "logit": "Regresión logística",
              "deportivo_cal": "Combinación de modelos (elegida en validación)", "market": "Consenso de mercado sin margen",
              "combinado": "Deportivo v2 + mercado"}
    for key, lab in labels.items():
        p = G.loc[same, f"p_{key}"].to_numpy()
        pa = G.loc[same, f"pred_a_{key}"] if f"pred_a_{key}" in G else (G.loc[same, "pred_a_deportivo"] if key == "deportivo_cal" else None)
        pb = G.loc[same, f"pred_b_{key}"] if f"pred_b_{key}" in G else (G.loc[same, "pred_b_deportivo"] if key == "deportivo_cal" else None)
        mm = metrics(p, G[same], pa, pb)
        mm["label"] = lab
        mm["calibration"] = calibration(p, G[same])
        table[key] = mm
    val_table = {k: metrics(G.loc[V & has_mkt, f"p_{k}"].to_numpy(), G[V & has_mkt]) for k in labels}
    # Decisión: la probabilidad final es el combinado sólo si mejora al deportivo en validación
    use_market = val_table["combinado"]["log_loss"] < val_table["ridge_inj"]["log_loss"] - 0.0005
    by_season = {}
    for s in test:
        m = same & (G["season"] == s).to_numpy()
        if m.sum():
            by_season[int(s)] = {k: metrics(G.loc[m, f"p_{k}"].to_numpy(), G[m])["brier"]
                                 for k in ("original", "ridge_inj", "deportivo_cal", "market", "combinado")}
    return {
        "G": G, "weights": weights, "point_weights": pw, "sd_choice": sd_choice, "elo": elo_best,
        "use_platt": use_platt, "platt": platt, "combiner": comb, "use_market": use_market,
        "test_table": table, "val_table": val_table, "by_season": by_season,
        "n_same_games": int(same.sum()), "val": val, "test": test,
    }


# ----------------------------------------------------------------------- detector de sorpresas
UPSET_INPUTS = ["logit_fav", "mkt_gap", "qb_cert_fav", "inj_fav", "inj_dog",
                "x_fav", "x_dog", "st_fav"] + [f"{s}_fav" for s in UPSET_SIGNALS] + [f"{s}_dog" for s in UPSET_SIGNALS]


def upset_frame(G: pd.DataFrame, feat: pd.DataFrame, p_col: str) -> pd.DataFrame:
    """Variables del detector desde la perspectiva del favorito (según p_col)."""
    f = feat.set_index(["game_id", "team"])
    p = G[p_col].to_numpy()
    fav_home = p >= 0.5
    fav = np.where(fav_home, G["team_a"], G["team_b"]); dog = np.where(fav_home, G["team_b"], G["team_a"])
    F = f.reindex(list(zip(G["game_id"], fav))); D = f.reindex(list(zip(G["game_id"], dog)))
    inj_cols = [c for c in V2_FEATURES if c.startswith("f_inj")]
    x_cols = ["f_x_pass", "f_x_rush", "f_x_explosive"]
    out = pd.DataFrame({
        "game_id": G["game_id"].to_numpy(), "season": G["season"].to_numpy(),
        "p_fav": np.where(fav_home, p, 1 - p), "fav": fav, "dog": dog,
        "logit_fav": logit(np.where(fav_home, p, 1 - p)),
        "mkt_gap": np.where(G["p_market"].notna(), np.where(fav_home, G["p_market"], 1 - G["p_market"]) - np.where(fav_home, p, 1 - p), 0.0),
        "qb_cert_fav": F["qb_certainty"].to_numpy(),
        "inj_fav": F[inj_cols].sum(axis=1).to_numpy(), "inj_dog": D[inj_cols].sum(axis=1).to_numpy(),
        "x_fav": F[x_cols].sum(axis=1).to_numpy(), "x_dog": D[x_cols].sum(axis=1).to_numpy(),
        "st_fav": F["f_st"].to_numpy(),
    })
    for s in UPSET_SIGNALS:
        out[f"{s}_fav"] = F[s].to_numpy(); out[f"{s}_dog"] = D[s].to_numpy()
    res = np.where(G["pts_a"] > G["pts_b"], 1.0, np.where(G["pts_a"] < G["pts_b"], 0.0, 0.5))
    out["decided"] = res != 0.5
    out["upset"] = np.where(out["decided"], (res == 1) != fav_home, False)
    return out


class UpsetDetector:
    def fit(self, U: pd.DataFrame, C: float = 0.1) -> "UpsetDetector":
        from sklearn.linear_model import LogisticRegression
        U = U[U["decided"]]
        A = U[UPSET_INPUTS].to_numpy(float)
        self.mean = np.nanmean(A, axis=0); self.sd = np.nanstd(A, axis=0); self.sd[self.sd == 0] = 1
        self.m = LogisticRegression(C=C, max_iter=2000).fit(self._z(A), U["upset"].astype(int))
        return self

    def _z(self, A):
        Z = (A - self.mean) / self.sd
        return np.where(np.isfinite(Z), Z, 0.0)

    def predict(self, U: pd.DataFrame) -> np.ndarray:
        return self.m.predict_proba(self._z(U[UPSET_INPUTS].to_numpy(float)))[:, 1]

    def contributions(self, row: pd.Series) -> dict[str, float]:
        z = self._z(row[UPSET_INPUTS].to_numpy(float).reshape(1, -1))[0]
        return {k: float(c * v) for k, c, v in zip(UPSET_INPUTS, self.m.coef_[0], z)}


def evaluate_upsets(U: pd.DataFrame, val: list[int], test: list[int]) -> dict:
    """Detector walk-forward vs. la probabilidad del modelo y vs. la regla del 60%."""
    preds = []
    for s in test:
        tr = U[(U["season"] < s) & (U["season"] >= min(val))]
        if tr["decided"].sum() < 200:
            continue
        det = UpsetDetector().fit(tr)
        te = U[U["season"] == s].copy()
        te["p_upset_det"] = det.predict(te)
        # umbral de alerta elegido en las temporadas de entrenamiento: maximiza F1
        trp = det.predict(tr[tr["decided"]])
        ths = np.linspace(0.25, 0.5, 26)
        def f1(th, p, yy):
            mm = upset_metrics(p >= th, yy)
            r, pr = mm["recall"] or 0, mm["precision"] or 0
            return 2 * r * pr / (r + pr) if r + pr else 0
        te["threshold"] = max(ths, key=lambda th: f1(th, trp, tr.loc[tr["decided"], "upset"].to_numpy()))
        preds.append(te)
    P = pd.concat(preds)
    P = P[P["decided"]]
    y = P["upset"].to_numpy(float)
    base = 1 - P["p_fav"].to_numpy()
    def ll(p):
        p = np.clip(p, 1e-4, 1 - 1e-4)
        return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))
    out = {
        "games": int(len(P)), "upset_rate": float(y.mean()),
        "brier_model_implied": float(np.mean((base - y) ** 2)), "brier_detector": float(np.mean((P["p_upset_det"] - y) ** 2)),
        "logloss_model_implied": ll(base), "logloss_detector": ll(P["p_upset_det"].to_numpy()),
        "rule_60": upset_metrics(P["p_fav"] < 0.60, y.astype(bool)),
        "detector": upset_metrics(P["p_upset_det"] >= P["threshold"], y.astype(bool)),
        "threshold_mean": float(P["threshold"].mean()),
    }
    # ¿Distingue "favorito vulnerable" de "partido parejo"? Entre favoritos de 60%+,
    # comparar la tasa de sorpresas en las alertas del detector vs. el resto.
    strong = P["p_fav"] >= 0.60
    alert = P["p_upset_det"] >= P["threshold"]
    out["fav60_alerted"] = {"n": int((strong & alert).sum()), "upset_rate": float(P.loc[strong & alert, "upset"].mean()) if (strong & alert).any() else None,
                            "expected": float((1 - P.loc[strong & alert, "p_fav"]).mean()) if (strong & alert).any() else None}
    out["fav60_not_alerted"] = {"n": int((strong & ~alert).sum()), "upset_rate": float(P.loc[strong & ~alert, "upset"].mean()),
                                "expected": float((1 - P.loc[strong & ~alert, "p_fav"]).mean())}
    out["adds_value"] = out["logloss_detector"] < out["logloss_model_implied"] - 0.002
    return out


def save(obj, path):
    with open(path, "wb") as fh:
        pickle.dump(obj, fh)


def load(path):
    with open(path, "rb") as fh:
        return pickle.load(fh)
