"""Información disponible ANTES de cada partido (histórico y en vivo).

Sirve para dos cosas:
1. Backtest estricto: reconstruir, para cada partido histórico, lo que se sabía
   antes del inicio: el QB titular esperado (no el que finalmente jugó) y las
   bajas del reporte oficial final, sin mirar el resultado ni quién jugó.
2. Impacto individual de las bajas: el valor de cada jugador se mide por su
   participación reciente (snaps), su uso (objetivos + acarreos) y su
   producción defensiva (presiones, jugadas en cobertura), y los puntos que
   vale cada unidad se calibran con la historia (coeficientes del modelo), en
   lugar de valores fijos por posición.

Los jugadores cuestionables o dudosos entran ponderados por la probabilidad
EMPÍRICA de que jueguen, medida en los reportes oficiales 2016-hoy (si el
jugador apareció en los snaps de ese partido).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import db
from .qb import QBSnapshot

OL = {"T", "OT", "G", "C", "OL", "LT", "RT", "LG", "RG"}
SKILL = {"WR", "TE", "RB", "FB", "HB"}
FRONT = {"DE", "DT", "NT", "DL", "EDGE", "OLB", "LB", "ILB", "MLB"}
SECONDARY = {"CB", "S", "FS", "SS", "DB", "SAF"}
STATUSES = ("Out", "Doubtful", "Questionable")
RECENT_GAMES = 3
STARTER_SHARE = 0.6

INJ_FEATURES = ["f_inj_ol", "f_inj_ol_starters2", "f_inj_skill_usage", "f_inj_skill_snaps",
                "f_inj_opp_front", "f_inj_opp_pressure", "f_inj_opp_secondary", "f_inj_opp_coverage"]
INJ_LABELS = {
    "f_inj_ol": "Bajas en la línea ofensiva (snaps)",
    "f_inj_ol_starters2": "Continuidad de la línea: 2+ titulares fuera",
    "f_inj_skill_usage": "Bajas de receptores/corredores (uso)",
    "f_inj_skill_snaps": "Bajas de receptores/corredores (snaps)",
    "f_inj_opp_front": "Bajas en el frente defensivo rival (snaps)",
    "f_inj_opp_pressure": "Bajas de pass rushers rivales (presiones)",
    "f_inj_opp_secondary": "Bajas en la secundaria rival (snaps)",
    "f_inj_opp_coverage": "Bajas en la secundaria rival (jugadas en cobertura)",
}


def unit_of(pos: str | None) -> str | None:
    if not isinstance(pos, str):
        return None
    p = pos.upper()
    if p in OL:
        return "ol"
    if p in SKILL:
        return "skill"
    if p in FRONT:
        return "front"
    if p in SECONDARY:
        return "secondary"
    if p == "QB":
        return "qb"
    return None


class PregameData:
    """Tablas cargadas una vez y precálculos por equipo/partido."""

    def __init__(self) -> None:
        sched = db.read_table("schedule")
        self.games = sched[["game_id", "season", "week", "home_team", "away_team"]].copy()
        self.games["t"] = self.games["season"] * 30 + self.games["week"]
        tg = pd.concat([
            self.games.rename(columns={"home_team": "team"})[["game_id", "season", "week", "t", "team"]],
            self.games.rename(columns={"away_team": "team"})[["game_id", "season", "week", "t", "team"]],
        ])
        self.team_games = tg.sort_values("t")
        self.inj = db.read_table("injuries_official")
        self.snaps = db.read_table("snaps")
        self.players = db.read_table("player_games")
        pm = db.read_table("players_map")
        self.pfr_to_gsis = dict(zip(pm["pfr_id"], pm["gsis_id"])) if len(pm) else {}
        self.gsis_pos = dict(zip(pm["gsis_id"], pm["position"])) if len(pm) else {}
        self.qb = db.read_table("qb_games")
        self._prepare()

    # ------------------------------------------------------------ precálculos
    def _prepare(self) -> None:
        s = self.snaps.copy()
        s["gsis_id"] = s["pfr_player_id"].map(self.pfr_to_gsis)
        s = s.merge(self.games[["game_id", "t"]], on="game_id", how="left")
        s["unit"] = s["position"].map(unit_of)
        s["share"] = np.where(s["unit"].isin(["ol", "skill", "qb"]), s["offense_pct"], s["defense_pct"])
        s["played"] = (s[["offense_snaps", "defense_snaps", "st_snaps"]].fillna(0).sum(axis=1) > 0)
        self.snap_rows = s[s["gsis_id"].notna()]
        p = self.players.merge(self.games[["game_id", "t"]], on="game_id", how="left")
        p["touches"] = p["targets"] + p["carries"]
        tot = p.groupby(["game_id", "team"])[["touches", "pressures", "coverage_plays"]].transform("sum")
        for c in ("touches", "pressures", "coverage_plays"):
            p[f"{c}_share"] = np.where(tot[c] > 0, p[c] / tot[c], 0.0)
        self.usage_rows = p
        self.avail = self.availability_rates()
        # Índices por equipo para que las consultas por partido sean rápidas.
        self._snaps_by_team = {k: g for k, g in self.snap_rows.groupby("team")}
        self._usage_by_team = {k: g for k, g in self.usage_rows.groupby("team")}
        self._games_by_team = {k: g for k, g in self.team_games.groupby("team")}
        inj = self.inj[self.inj["report_status"].isin(STATUSES)]
        self._inj_by_key = {k: g for k, g in inj.groupby(["team", "season", "week"])}
        qb = self.qb.merge(self.games[["game_id", "t"]], on="game_id")
        self._qb_by_team = {k: g for k, g in qb.groupby("team")}

    def availability_rates(self) -> dict[tuple[str, str], float]:
        """P(juega | estado del reporte final), por unidad. Medido en la historia."""
        inj = self.inj[self.inj["report_status"].isin(STATUSES)].copy()
        inj = inj.merge(self.team_games[["game_id", "season", "week", "team"]], on=["season", "week", "team"], how="inner")
        played = set(zip(self.snap_rows.loc[self.snap_rows["played"], "game_id"], self.snap_rows.loc[self.snap_rows["played"], "gsis_id"]))
        inj["played"] = [(g, p) in played for g, p in zip(inj["game_id"], inj["gsis_id"])]
        inj["unit"] = inj["position"].map(unit_of).fillna("otros")
        # Sólo jugadores con vínculo de id que aparecen en los snaps de su equipo esa
        # temporada (si no, un jugador sin vínculo contaría como "no jugó").
        seen = set(zip(self.snap_rows["season"], self.snap_rows["team"], self.snap_rows["gsis_id"]))
        inj = inj[[k in seen for k in zip(inj["season"], inj["team"], inj["gsis_id"])]]
        out = {}
        for (st, unit), g in inj.groupby(["report_status", "unit"]):
            out[(st, unit)] = float(g["played"].mean())
        for st, g in inj.groupby("report_status"):
            out[(st, "*")] = float(g["played"].mean())
        out[("_n", "*")] = int(len(inj))
        return out

    def p_play(self, status: str | None, unit: str | None) -> float:
        if status not in STATUSES:
            return 1.0
        if status == "Out":
            return 0.0
        return self.avail.get((status, unit or "*"), self.avail.get((status, "*"), 0.5))

    # ------------------------------------------------------------ valores por jugador
    def recent_values(self, team: str, t: float) -> pd.DataFrame:
        """Snaps y uso de cada jugador en los últimos partidos del equipo antes de t."""
        tg = self._games_by_team.get(team, self.team_games.iloc[0:0])
        tg = tg[tg["t"] < t]
        games = list(tg["game_id"].tail(RECENT_GAMES))
        if not games:
            return pd.DataFrame(columns=["gsis_id", "unit", "share", "touches_share", "pressures_share", "coverage_plays_share"])
        n = len(games)
        s = self._snaps_by_team.get(team, self.snap_rows.iloc[0:0])
        s = s[s["game_id"].isin(games)]
        snaps = s.groupby("gsis_id").agg(share=("share", "sum"), unit=("unit", "last"))
        snaps["share"] /= n
        u = self._usage_by_team.get(team, self.usage_rows.iloc[0:0])
        u = u[u["game_id"].isin(games)]
        use = u.groupby("gsis_id")[["touches_share", "pressures_share", "coverage_plays_share"]].sum() / n
        out = snaps.join(use, how="outer").fillna({"share": 0.0, "touches_share": 0.0, "pressures_share": 0.0,
                                                    "coverage_plays_share": 0.0})
        out["unit"] = out["unit"].fillna(pd.Series({g: unit_of(self.gsis_pos.get(g)) for g in out.index}))
        return out.reset_index()

    def unit_features(self, values: pd.DataFrame, missing: dict[str, float]) -> dict:
        """Suma de la participación de los ausentes (ponderada por la prob. de NO jugar)."""
        f = {k: 0.0 for k in ("ol", "ol_starters", "skill_usage", "skill_snaps", "front", "pressure", "secondary", "coverage")}
        if values.empty or not missing:
            return f
        v = values[values["gsis_id"].isin(missing)]
        for r in v.itertuples(index=False):
            w = missing[r.gsis_id]
            if r.unit == "ol":
                f["ol"] += w * r.share
                f["ol_starters"] += w * (r.share >= STARTER_SHARE)
            elif r.unit == "skill":
                f["skill_usage"] += w * r.touches_share
                f["skill_snaps"] += w * r.share
            elif r.unit == "front":
                f["front"] += w * r.share
                f["pressure"] += w * r.pressures_share
            elif r.unit == "secondary":
                f["secondary"] += w * r.share
                f["coverage"] += w * r.coverage_plays_share
        return f

    # ------------------------------------------------------------ reportes históricos
    def report_missing(self, team: str, season: int, week: int) -> dict[str, float]:
        """Probabilidad de NO jugar de cada jugador según el reporte final de esa semana."""
        r = self._inj_by_key.get((team, season, week))
        if r is None:
            return {}
        return {g: 1.0 - self.p_play(st, unit_of(pos)) for g, st, pos in zip(r["gsis_id"], r["report_status"], r["position"])}

    def report_status(self, team: str, season: int, week: int) -> dict[str, str]:
        r = self._inj_by_key.get((team, season, week))
        return {} if r is None else dict(zip(r["gsis_id"], r["report_status"]))

    # ------------------------------------------------------------ QB esperado antes del partido
    def expected_qb(self, team: str, t: float, statuses: dict[str, str]) -> list[tuple[str | None, float]]:
        """[(QB, peso)]: titular del último partido salvo baja en el reporte; si no, el siguiente."""
        q = self._qb_by_team.get(team)
        if q is None:
            return [(None, 1.0)]
        q = q[q["t"] < t]
        if q.empty:
            return [(None, 1.0)]
        last_game = q[q["t"] == q["t"].max()]
        starter = last_game.sort_values("dropbacks", ascending=False)["gsis_id"].iloc[0]
        recent = q[q["t"] >= t - 40].groupby("gsis_id").agg(db=("dropbacks", "sum"), last=("t", "max"))
        backups = recent.drop(index=starter, errors="ignore")
        backups = backups[[statuses.get(b) != "Out" for b in backups.index]]
        backup = backups.sort_values(["last", "db"], ascending=False).index[0] if len(backups) else None
        p = self.p_play(statuses.get(starter), "qb")
        if p >= 1.0:
            return [(starter, 1.0)]
        return [(starter, p), (backup, 1.0 - p)]

    def qb_features(self, qsnap: QBSnapshot, team: str, mix: list[tuple[str | None, float]]) -> dict:
        d = lv = 0.0
        for qb, w in mix:
            f = qsnap.features(team, qb if qb is not None else "__reemplazo__")
            d += w * f["qb_delta"]
            lv += w * f["qb_level"]
        return {"qb_delta": d, "qb_level": lv}


def injury_features(own: dict, opp: dict) -> dict:
    """Variables del modelo para la ofensiva de un equipo: sus bajas ofensivas y las defensivas del rival."""
    return {
        "f_inj_ol": own["ol"], "f_inj_ol_starters2": max(own["ol_starters"] - 1.0, 0.0),
        "f_inj_skill_usage": own["skill_usage"], "f_inj_skill_snaps": own["skill_snaps"],
        "f_inj_opp_front": opp["front"], "f_inj_opp_pressure": opp["pressure"],
        "f_inj_opp_secondary": opp["secondary"], "f_inj_opp_coverage": opp["coverage"],
    }
