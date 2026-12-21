"""Variables de la versión 2 (modelo deportivo ampliado) con información previa al partido.

Añade a las variables del modelo original:
* QB titular ESPERADO antes del partido (backtest estricto): titular del último
  partido salvo baja en el reporte final; si está en duda, mezcla ponderada por
  la probabilidad empírica de que juegue.
* Bajas individualizadas (pregame.py) calibradas con la historia.
* Cruces tácticos no lineales: productos de fortalezas y debilidades
  estandarizadas (pase, carrera, protección vs presión, explosivas) y QB contra
  blitz (charting FTN, desde 2022).
* Equipos especiales (EPA ajustado por rival).
* Señales de inestabilidad para el detector de sorpresas (no entran al modelo
  de puntos): volatilidad, deterioro reciente, suerte en el marcador,
  dependencia de un jugador.

Clima en el backtest estricto: no hay archivo de pronósticos históricos, así
que se usa el clima registrado más un error aleatorio del tamaño del error
típico de un pronóstico a 1-2 días (viento ±3.5 mph, temperatura ±3 °F). El
modelo en vivo usa el pronóstico real.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .model import FEATURES, matchup_features
from .pregame import INJ_FEATURES, PregameData, injury_features
from .qb import QBModel
from .ratings import TEAMS, Snapshot, snapshot

CTX_COLS = ["loc", "rest_diff", "tz_shift", "miles", "wind_eff", "cold_eff"]
MATCHUP_FEATURES = ["f_x_pass", "f_x_rush", "f_x_protect", "f_x_explosive", "f_x_blitz", "f_st"]
V2_FEATURES = FEATURES + INJ_FEATURES + MATCHUP_FEATURES
UPSET_SIGNALS = ["u_volatility", "u_trend", "u_luck", "u_dependency", "u_to_rate"]
V2_LABELS = {
    "f_x_pass": "Cruce pase ofensivo × defensa de pase rival",
    "f_x_rush": "Cruce carrera × defensa contra la carrera",
    "f_x_protect": "Cruce protección del QB × presión rival",
    "f_x_explosive": "Cruce jugadas explosivas × explosivas permitidas",
    "f_x_blitz": "QB contra blitz × frecuencia de blitz rival",
    "f_st": "Equipos especiales (ajustado por rival)",
}
WIND_FORECAST_SD = 3.5
TEMP_FORECAST_SD = 3.0


def _z(snap: Snapshot, metric: str) -> tuple[dict, dict] | None:
    r = snap.get(metric)
    if r is None:
        return None
    off = np.array([r.off[t] for t in TEAMS]); de = np.array([r.deff[t] for t in TEAMS])
    so, sd = off.std() or 1.0, de.std() or 1.0
    return ({t: r.off[t] / so for t in TEAMS}, {t: r.deff[t] / sd for t in TEAMS})


class MatchupCache:
    """z-scores de los ratings de una fecha de corte (se calculan una vez por semana)."""

    def __init__(self, snap: Snapshot) -> None:
        self.snap = snap
        self.z = {m: _z(snap, m) for m in ("pepa", "repa", "sack_rate", "expl", "blitz_rate", "blitz_epa")}

    def _prod(self, metric: str, off: str, deff: str, sign_off: float = 1.0, sign_def: float = 1.0) -> float:
        z = self.z.get(metric)
        if z is None:
            return np.nan
        return float(sign_off * z[0][off] * sign_def * z[1][deff])

    def features(self, team: str, opp: str) -> dict:
        st = self.snap.get("st")
        blitz = np.nan
        if self.z.get("blitz_rate") is not None and self.z.get("blitz_epa") is not None:
            # QB eficaz contra blitz (rating ofensivo de EPA vs blitz) × defensa que blitzea mucho
            blitz = float(self.z["blitz_epa"][0][team] * self.z["blitz_rate"][1][opp])
        return {
            # ofensiva buena (z>0) contra defensa que permite mucho (z>0): producto positivo
            "f_x_pass": self._prod("pepa", team, opp),
            "f_x_rush": self._prod("repa", team, opp),
            # sack_rate: valores altos = malo para la ofensiva y bueno para la defensa
            "f_x_protect": self._prod("sack_rate", team, opp),
            "f_x_explosive": self._prod("expl", team, opp),
            "f_x_blitz": blitz,
            "f_st": (st.off[team] + st.deff[opp]) if st is not None else np.nan,
        }


class TeamHistory:
    """Series por equipo para las señales del detector de sorpresas."""

    def __init__(self, tg: pd.DataFrame) -> None:
        t = tg.copy()
        t["epa_play"] = t["epa_sum"] / t["plays"]
        opp = t[["game_id", "team", "epa_play"]].rename(columns={"team": "opp", "epa_play": "opp_epa_play"})
        t = t.merge(opp, on=["game_id", "opp"], how="left")
        t["epa_margin"] = (t["epa_play"] - t["opp_epa_play"]) * t["plays"]
        t["pt_margin"] = t["pts_for"] - t["pts_against"]
        self.by_team = {k: g.sort_values("t") for k, g in t.groupby("team")}

    def signals(self, team: str, now_t: float, players: pd.DataFrame | None = None) -> dict:
        g = self.by_team.get(team)
        if g is None:
            return {k: np.nan for k in UPSET_SIGNALS}
        g = g[g["t"] < now_t].tail(8)
        if len(g) < 3:
            return {k: np.nan for k in UPSET_SIGNALS}
        last3, prev = g.tail(3), g.head(len(g) - 3)
        dep = np.nan
        if players is not None and len(players):
            dep = float(players["touches_share"].max())
        return {
            "u_volatility": float(g["epa_margin"].std()),
            "u_trend": float(last3["epa_margin"].mean() - (prev["epa_margin"].mean() if len(prev) else last3["epa_margin"].mean())),
            "u_luck": float((g["pt_margin"] - g["epa_margin"]).mean()),
            "u_dependency": dep,
            "u_to_rate": float(((g["ints"].fillna(0) + g["fum_lost"].fillna(0)) / g["plays"]).mean()),
        }


def build(tg_all: pd.DataFrame, tg: pd.DataFrame, params: dict, first_season: int, pre: PregameData,
          qbm: QBModel, starters: dict, strict: bool = True, seed: int = 7) -> pd.DataFrame:
    """Variables v2 walk-forward para cada fila equipo-partido jugada desde first_season.

    strict=True: QB esperado antes del partido y clima con error de pronóstico.
    strict=False: QB que realmente jugó y clima observado (backtest original).
    """
    rng = np.random.default_rng(seed)
    hist = TeamHistory(tg)
    rows = []
    target = tg_all[(tg_all["season"] >= first_season) & tg_all["pts_for"].notna()]
    for (season, week), grp in target.groupby(["season", "week"]):
        now_t = season * 30 + week
        snap = snapshot(tg, now_t, params)
        mc = MatchupCache(snap)
        qsnap = qbm.at(season, week)
        cache: dict[str, tuple] = {}
        for team in set(grp["team"]):
            vals = pre.recent_values(team, now_t)
            statuses = pre.report_status(team, season, week)
            missing = pre.report_missing(team, season, week)
            cache[team] = (vals, statuses, pre.unit_features(vals, missing))
        weather_noise = {}
        for r in grp.itertuples(index=False):
            if r.game_id not in weather_noise:
                weather_noise[r.game_id] = (rng.normal(0, WIND_FORECAST_SD), rng.normal(0, TEMP_FORECAST_SD))
            ctx = {c: getattr(r, c) for c in CTX_COLS}
            ctx = {k: (0.0 if (v is None or (isinstance(v, float) and np.isnan(v))) else v) for k, v in ctx.items()}
            if strict and r.outdoor:
                dw, dt = weather_noise[r.game_id]
                wind = (r.wind if not pd.isna(r.wind) else 0.0) + dw
                temp = r.temp if not pd.isna(r.temp) else np.nan
                ctx["wind_eff"] = max(0.0, wind - 10)
                ctx["cold_eff"] = max(0.0, 40 - (temp + dt)) if not pd.isna(temp) else 0.0
            vals, statuses, own_units = cache[r.team]
            if strict:
                mix = pre.expected_qb(r.team, now_t, statuses)
                ctx.update(pre.qb_features(qsnap, r.team, mix))
                qb_certain = max(w for _, w in mix)
            else:
                ctx.update(qsnap.features(r.team, starters.get((r.game_id, r.team))))
                qb_certain = 1.0
            f = matchup_features(snap, r.team, r.opp, ctx)
            opp_units = cache[r.opp][2] if r.opp in cache else pre.unit_features(pd.DataFrame(), {})
            f.update(injury_features(own_units, opp_units))
            f.update(mc.features(r.team, r.opp))
            f.update(hist.signals(r.team, now_t, vals))
            f.update(game_id=r.game_id, season=season, week=week, team=r.team, opp=r.opp, loc=r.loc,
                     game_type=r.game_type, pts=r.pts_for, pts_against=r.pts_against, qb_certainty=qb_certain)
            rows.append(f)
    return pd.DataFrame(rows)
