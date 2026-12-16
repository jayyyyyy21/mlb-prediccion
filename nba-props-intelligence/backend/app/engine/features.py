"""Construcción de variables "a fecha" (sin fuga de información futura).

Todas las variables de una fila se calculan exclusivamente con partidos ANTERIORES a esa fila
(filtros recursivos desplazados). Esto permite usar el mismo código para:
  * entrenar los modelos de contexto,
  * el backtest cronológico,
  * las predicciones de la jornada (se añaden filas "sintéticas" para los partidos futuros).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.signal import lfilter
from sqlalchemy import text

from ..arenas import ARENAS, HIGH_ALTITUDE_M, TZ_OFFSET, haversine_km
from ..db import engine

BASE_STATS = ["pts", "tpm", "oreb", "dreb", "ast", "stl", "blk"]
AUX_STATS = ["fga", "tpa", "fta", "fgm", "tov", "pf", "reb"]
HALFLIVES = (8, 20, 50)  # en partidos jugados
ZONES = ["rim", "paint", "mid", "three_cs", "three_pu"]
ACTIONS = ["act_drive", "act_cut", "act_post", "act_putback", "act_pullup2"]
POS_GROUPS = ("G", "F", "C")


def pos_group(p: str | None) -> str:
    if not p:
        return "F"
    p = p.upper()
    if p.startswith("C"):
        return "C"
    if p in ("PG", "SG", "G") or p.startswith("G"):
        return "G"
    return "F"


def decayed_prev_sum(values: np.ndarray, groups: np.ndarray, halflife: float) -> np.ndarray:
    """s_t = sum_{j<t} w^{t-1-j} x_j dentro de cada grupo (excluye la fila actual).

    `groups` debe venir ordenado (filas contiguas por grupo, orden cronológico dentro de cada uno).
    """
    w = 0.5 ** (1.0 / halflife)
    out = np.zeros_like(values, dtype=float)
    if len(values) == 0:
        return out
    bounds = np.flatnonzero(np.r_[True, groups[1:] != groups[:-1], True])
    for a, b in zip(bounds[:-1], bounds[1:]):
        out[a:b] = lfilter([0.0, 1.0], [1.0, -w], values[a:b])
    return out


def asof_cumsum(daily: pd.DataFrame, times: pd.Series) -> pd.DataFrame:
    """Para cada instante en `times`, suma de las filas de `daily` con índice estrictamente anterior."""
    idx = daily.index.to_numpy()
    cs = np.vstack([np.zeros((1, daily.shape[1])), daily.to_numpy(float).cumsum(axis=0)])
    pos = np.searchsorted(idx, pd.DatetimeIndex(times).to_numpy(), side="left")
    return pd.DataFrame(cs[pos], columns=daily.columns)


def prev_rolling_sum(df: pd.DataFrame, col: str, key: str, n: int) -> pd.Series:
    return df.groupby(key, sort=False)[col].transform(lambda s: s.shift(1).rolling(n, min_periods=1).sum()).fillna(0)


@dataclass
class Frames:
    pg: pd.DataFrame  # filas jugador-partido (incluye DNP y sintéticas)
    tg: pd.DataFrame  # filas equipo-partido
    sp: pd.DataFrame  # perfiles de tiro


def load_frames(seasons: list[int] | None = None) -> Frames:
    cond = ""
    if seasons:
        cond = "WHERE g.season IN (" + ",".join(str(int(s)) for s in seasons) + ")"
    pg = pd.read_sql(
        text(
            f"""SELECT pg.*, g.local_date, g.season, g.season_type, g.home_id, g.away_id,
                       g.home_score, g.away_score, g.start_time, g.periods
                FROM player_games pg JOIN games g ON g.id = pg.game_id {cond}"""
        ),
        engine,
    )
    tg = pd.read_sql(
        text(
            f"""SELECT tg.*, g.local_date, g.season, g.home_id AS venue_team, g.start_time
                FROM team_games tg JOIN games g ON g.id = tg.game_id {cond}"""
        ),
        engine,
    )
    sp = pd.read_sql(
        text(f"""SELECT sp.* FROM shot_profiles sp JOIN games g ON g.id = sp.game_id {cond}"""), engine
    )
    for df in (pg, tg):
        df["start_time"] = pd.to_datetime(df["start_time"], utc=True)
    pg["synthetic"] = False
    tg["synthetic"] = False
    return Frames(pg=pg, tg=tg, sp=sp)


def add_synthetic_games(fr: Frames, games: list[dict]) -> Frames:
    """Añade partidos futuros.

    games: [{game_id, start_time, local_date, home_id, away_id, season,
             players: [{player_id, team_id, position, absent(bool), play_prob(float)}]}]
    """
    prow, trow = [], []
    for g in games:
        for side, tid, oid in ((True, g["home_id"], g["away_id"]), (False, g["away_id"], g["home_id"])):
            trow.append(dict(
                game_id=g["game_id"], team_id=tid, opp_id=oid, home=side, start_time=g["start_time"],
                local_date=g["local_date"], season=g["season"], venue_team=g["home_id"], synthetic=True,
            ))
        for p in g["players"]:
            home = p["team_id"] == g["home_id"]
            prow.append(dict(
                game_id=g["game_id"], player_id=p["player_id"], team_id=p["team_id"],
                opp_id=g["away_id"] if home else g["home_id"], home=home, starter=False,
                dnp=bool(p.get("absent")), position=p.get("position"), minutes=np.nan,
                start_time=g["start_time"], local_date=g["local_date"], season=g["season"], season_type=2,
                home_id=g["home_id"], away_id=g["away_id"], synthetic=True,
                play_prob=p.get("play_prob", 1.0),
            ))
    pg = pd.concat([fr.pg, pd.DataFrame(prow)], ignore_index=True) if prow else fr.pg
    tg = pd.concat([fr.tg, pd.DataFrame(trow)], ignore_index=True) if trow else fr.tg
    return Frames(pg=pg, tg=tg, sp=fr.sp)


# ------------------------------------------------------------------------------------------
def _team_features(tg: pd.DataFrame) -> pd.DataFrame:
    """Ritmo, eficiencia y lo que permite cada defensa, a fecha."""
    tg = tg.sort_values(["start_time", "game_id"]).reset_index(drop=True)
    stat_cols = ["pts", "fga", "fgm", "tpa", "tpm", "fta", "oreb", "dreb", "ast", "tov", "possessions", "blk"]
    opp = tg[["game_id", "team_id"] + stat_cols].rename(columns={c: f"o_{c}" for c in stat_cols + ["team_id"]})
    t = tg.merge(opp, on="game_id", how="left")
    t = t[t["o_team_id"] != t["team_id"]].copy()
    real = ~t["synthetic"].astype(bool)
    t = t.copy()
    for c in stat_cols + [f"o_{c}" for c in stat_cols]:
        t[c] = t[c].where(real, 0.0).fillna(0.0)
    t["one"] = real.astype(float)
    t = t.sort_values(["team_id", "start_time", "game_id"]).reset_index(drop=True)
    grp = t["team_id"].to_numpy()
    H = 25
    cols = ["one", "possessions", "pts", "o_pts", "o_tpm", "o_tpa", "o_ast", "o_fga", "o_fgm", "o_oreb", "o_dreb",
            "oreb", "dreb", "fga", "fgm", "tov", "o_tov", "blk"]
    S = {c: decayed_prev_sum(t[c].to_numpy(float), grp, H) for c in cols}
    # Liga a fecha (acumulado por día, excluyendo el día actual)
    daily = t[~t["synthetic"].astype(bool)].groupby("start_time")[cols].sum().sort_index()
    lg = asof_cumsum(daily, t["start_time"])

    def shrink(num, den, lg_num, lg_den, k):
        lg_rate = lg_num / np.maximum(lg_den, 1e-9)
        return (num + k * lg_rate) / (den + k), lg_rate

    out = t[["game_id", "team_id", "opp_id", "start_time", "home", "venue_team", "synthetic"]].copy()
    g_eff = np.maximum(S["one"], 0)
    k_games = 8.0
    pace, lg_pace = shrink(S["possessions"], g_eff, lg["possessions"].to_numpy(), lg["one"].to_numpy(), k_games)
    out["pace"] = pace
    out["lg_pace"] = lg_pace
    ortg, lg_ortg = shrink(S["pts"], S["possessions"], lg["pts"].to_numpy(), lg["possessions"].to_numpy(), 800)
    drtg, _ = shrink(S["o_pts"], S["possessions"], lg["o_pts"].to_numpy(), lg["possessions"].to_numpy(), 800)
    out["ortg"] = ortg * 100
    out["drtg"] = drtg * 100
    out["lg_ortg"] = lg_ortg * 100
    P = S["possessions"]
    LP = lg["possessions"].to_numpy()

    def rel(num_col, k=800):
        r, l = shrink(S[num_col], P, lg[num_col].to_numpy(), LP, k)
        return r / np.maximum(l, 1e-9)

    out["def_pts"] = rel("o_pts")
    out["def_tpm"] = rel("o_tpm")
    out["def_tpa"] = rel("o_tpa")
    out["def_ast"] = rel("o_ast")
    out["def_fga"] = rel("o_fga")
    out["off_tov"] = rel("tov")  # pérdidas propias por posesión (para robos del rival)
    # Rebote: % de rebote ofensivo permitido (1 - DREB% propio) y fallos generados por la ofensiva
    own_miss = S["fga"] - S["fgm"]
    lg_own_miss = lg["fga"].to_numpy() - lg["fgm"].to_numpy()
    o_miss = S["o_fga"] - S["o_fgm"]
    lg_o_miss = lg["o_fga"].to_numpy() - lg["o_fgm"].to_numpy()
    lg_oreb_rate = lg["o_oreb"].to_numpy() / np.maximum(lg_o_miss, 1)
    def_oreb_allowed = (S["o_oreb"] + 300 * lg_oreb_rate) / (o_miss + 300)
    out["def_oreb"] = def_oreb_allowed / np.maximum(lg_oreb_rate, 1e-9)
    # Fallos que la ofensiva de este equipo deja disponibles para el rebote defensivo del rival
    lg_avail = (lg_own_miss - lg["oreb"].to_numpy()) / np.maximum(LP, 1)
    avail = ((own_miss - S["oreb"]) + 800 * lg_avail) / (P + 800)
    out["off_dreb_avail"] = avail / np.maximum(lg_avail, 1e-9)
    out["net"] = out["ortg"] - out["drtg"]
    out["games_played"] = S["one"]
    return out


def _schedule_features(tg: pd.DataFrame) -> pd.DataFrame:
    t = tg.sort_values(["team_id", "start_time"]).reset_index(drop=True)
    t["prev_time"] = t.groupby("team_id")["start_time"].shift(1)
    t["prev_venue"] = t.groupby("team_id")["venue_team"].shift(1)
    rest = (t["start_time"] - t["prev_time"]).dt.total_seconds() / 86400
    t["rest_days"] = rest.round().clip(upper=5).fillna(5)
    t["b2b"] = (t["rest_days"] <= 1).astype(float)
    t["travel_km"] = [
        haversine_km(str(a), str(b)) if isinstance(a, str) else 0.0 for a, b in zip(t["prev_venue"], t["venue_team"])
    ]
    t["tz_shift"] = [
        abs(TZ_OFFSET[ARENAS[b]["tz"]] - TZ_OFFSET[ARENAS[a]["tz"]]) if isinstance(a, str) and a in ARENAS and b in ARENAS else 0
        for a, b in zip(t["prev_venue"], t["venue_team"])
    ]
    t["altitude_away"] = [
        float(ARENAS.get(str(v), {}).get("alt", 0) >= HIGH_ALTITUDE_M and str(v) != str(tm))
        for v, tm in zip(t["venue_team"], t["team_id"])
    ]
    # partidos en los últimos 4 días (densidad del calendario)
    return t[["game_id", "team_id", "rest_days", "b2b", "travel_km", "tz_shift", "altitude_away"]]


def build_features(fr: Frames) -> pd.DataFrame:
    pg = fr.pg.copy()
    pg["pos_g"] = pg["position"].map(pos_group)
    pg["played"] = (~pg["dnp"].astype(bool)) & (pg["minutes"].fillna(0) > 0)
    pg = pg.sort_values(["player_id", "start_time", "game_id"]).reset_index(drop=True)
    for c in BASE_STATS + AUX_STATS + ["minutes"]:
        pg[c] = pd.to_numeric(pg[c], errors="coerce")
    grp = pg["player_id"].to_numpy()
    played = pg["played"].to_numpy(float)

    # --- sumas con decaimiento (solo partidos jugados) para tasas por minuto
    for h in HALFLIVES:
        pg[f"S{h}_min"] = decayed_prev_sum((pg["minutes"].fillna(0) * played).to_numpy(), grp, h)
        pg[f"S{h}_g"] = decayed_prev_sum(played, grp, h)
        for c in BASE_STATS + ["fga", "tpa", "fta", "tov", "pf", "fgm"]:
            pg[f"S{h}_{c}"] = decayed_prev_sum((pg[c].fillna(0) * played).to_numpy(), grp, h)
    pg["n_prev_games"] = pg.groupby("player_id")["played"].cumsum() - pg["played"].astype(int)
    # Últimos 5 jugados (forma reciente)
    pl = pg[pg["played"]].copy()
    for c in BASE_STATS + ["minutes"]:
        pl[f"L5_{c}"] = pl.groupby("player_id")[c].transform(lambda s: s.rolling(5, min_periods=1).sum())
    # forward-fill "hasta el partido anterior" para todas las filas
    last5 = pl[["player_id", "start_time"] + [f"L5_{c}" for c in BASE_STATS + ["minutes"]]]
    pg = pd.merge_asof(
        pg.sort_values("start_time"), last5.sort_values("start_time"), on="start_time", by="player_id",
        allow_exact_matches=False, direction="backward",
    ).sort_values(["player_id", "start_time", "game_id"]).reset_index(drop=True)
    for c in BASE_STATS + ["minutes"]:
        pg[f"L5_{c}"] = pg[f"L5_{c}"].fillna(0)
    grp = pg["player_id"].to_numpy()
    played = pg["played"].to_numpy(float)

    # Minutos: medias recientes
    pg["min_ew5"] = decayed_prev_sum((pg["minutes"].fillna(0) * played).to_numpy(), grp, 5) / np.maximum(
        decayed_prev_sum(played, grp, 5), 1e-9
    )
    pg["min_ew15"] = pg["S20_min"] / np.maximum(pg["S20_g"], 1e-9)
    pg["starter_ew"] = decayed_prev_sum((pg["starter"].fillna(False).astype(float) * played).to_numpy(), grp, 5) / np.maximum(
        decayed_prev_sum(played, grp, 5), 1e-9
    )
    # Participación reciente (proporción de partidos del equipo en los que jugó)
    pg["played_share10"] = decayed_prev_sum(played, grp, 6) / np.maximum(
        decayed_prev_sum(np.ones(len(pg)), grp, 6), 1e-9
    )
    # Partidos consecutivos ausente antes de este
    absent = (~pg["played"]).astype(int)
    pg["miss_streak"] = 0
    streak = np.zeros(len(pg))
    prev_grp = None
    cur = 0
    for i, (gid, a) in enumerate(zip(grp, absent.to_numpy())):
        if gid != prev_grp:
            cur = 0
            prev_grp = gid
        streak[i] = cur
        cur = cur + 1 if a else 0
    pg["miss_streak"] = streak

    # Split local/visitante del propio jugador (por minuto, con fuerte contracción)
    for loc, mask in (("h", pg["home"].astype(bool)), ("a", ~pg["home"].astype(bool))):
        m = (mask.to_numpy() & pg["played"].to_numpy()).astype(float)
        pg[f"S_{loc}_min"] = decayed_prev_sum(pg["minutes"].fillna(0).to_numpy() * m, grp, 60)
        for c in ("pts", "ast", "oreb", "dreb"):
            pg[f"S_{loc}_{c}"] = decayed_prev_sum(pg[c].fillna(0).to_numpy() * m, grp, 60)

    # --- tasas de liga por grupo de posición, a fecha
    real = pg[pg["played"] & ~pg["synthetic"].astype(bool)]
    daily = real.groupby(["start_time", "pos_g"])[BASE_STATS + ["minutes"]].sum().unstack("pos_g").fillna(0).sort_index()
    cumpos = asof_cumsum(daily, pg["start_time"])
    for c in BASE_STATS:
        vals = np.zeros(len(pg))
        for pgp in POS_GROUPS:
            if (c, pgp) not in cumpos.columns:
                continue
            m = (pg["pos_g"] == pgp).to_numpy()
            vals[m] = cumpos[(c, pgp)].to_numpy()[m] / np.maximum(cumpos[("minutes", pgp)].to_numpy()[m], 1)
        pg[f"lgpos_{c}"] = vals

    # --- defensa rival frente al grupo de posición, a fecha
    dpos = real.groupby(["game_id", "opp_id", "pos_g", "start_time"])[BASE_STATS + ["minutes"]].sum().reset_index()
    keys = pg[["game_id", "opp_id", "pos_g", "start_time", "synthetic"]].drop_duplicates(["game_id", "opp_id", "pos_g"])
    dpos = keys.merge(dpos, on=["game_id", "opp_id", "pos_g", "start_time"], how="left").fillna(
        {c: 0 for c in BASE_STATS + ["minutes"]}
    )
    dpos = dpos.sort_values(["opp_id", "pos_g", "start_time"]).reset_index(drop=True)
    dg = (dpos["opp_id"].astype(str) + "|" + dpos["pos_g"]).to_numpy()
    dS = {c: decayed_prev_sum(dpos[c].to_numpy(float), dg, 30) for c in BASE_STATS + ["minutes"]}
    dpos = dpos.merge(
        pg[["game_id", "opp_id", "pos_g"] + [f"lgpos_{c}" for c in BASE_STATS]].drop_duplicates(["game_id", "opp_id", "pos_g"]),
        on=["game_id", "opp_id", "pos_g"], how="left",
    )
    K_POS = 1500.0
    for c in BASE_STATS:
        lgr = dpos[f"lgpos_{c}"].to_numpy()
        r = (dS[c] + K_POS * lgr) / (dS["minutes"] + K_POS)
        dpos[f"defpos_{c}"] = r / np.maximum(lgr, 1e-9)
    pg = pg.merge(dpos[["game_id", "opp_id", "pos_g"] + [f"defpos_{c}" for c in BASE_STATS]],
                  on=["game_id", "opp_id", "pos_g"], how="left")

    # --- equipos: ritmo, ratings, lo que permite la defensa, calendario
    tf = _team_features(fr.tg)
    sched = _schedule_features(fr.tg)
    own = tf[["game_id", "team_id", "pace", "lg_pace", "ortg", "drtg", "net", "off_tov", "off_dreb_avail", "games_played"]]
    own = own.rename(columns={c: f"tm_{c}" for c in own.columns if c not in ("game_id", "team_id")})
    opp = tf[["game_id", "team_id", "pace", "ortg", "drtg", "net", "def_pts", "def_tpm", "def_tpa", "def_ast", "def_fga",
              "def_oreb", "off_tov", "off_dreb_avail"]]
    opp = opp.rename(columns={c: f"op_{c}" for c in opp.columns if c not in ("game_id",)})
    pg = pg.merge(own, on=["game_id", "team_id"], how="left")
    pg = pg.merge(opp, left_on=["game_id", "opp_id"], right_on=["game_id", "op_team_id"], how="left")
    pg = pg.merge(sched, on=["game_id", "team_id"], how="left")
    pg["exp_poss"] = pg["tm_pace"] * pg["op_pace"] / np.maximum(pg["tm_lg_pace"], 1e-9)
    pg["log_pace_ratio"] = np.log(pg["exp_poss"] / np.maximum(pg["tm_pace"], 1e-9))
    # margen esperado (antes del intercepto de cancha local, que se ajusta en el modelo de partido)
    own_pts100 = (pg["tm_ortg"] + pg["op_drtg"]) / 2
    opp_pts100 = (pg["op_ortg"] + pg["tm_drtg"]) / 2
    pg["exp_margin_raw"] = (own_pts100 - opp_pts100) * pg["exp_poss"] / 100
    pg["actual_margin"] = np.where(
        pg["home"].astype(bool), pg["home_score"] - pg["away_score"], pg["away_score"] - pg["home_score"]
    )

    # --- perfil de tiro: cuotas del jugador y eficiencia que permite la defensa por zona/acción
    pg = _shot_features(pg, fr.sp)

    # --- bajas y regresos de compañeros (a fecha)
    pg = _teammate_features(pg)
    return pg


def _shot_features(pg: pd.DataFrame, sp: pd.DataFrame) -> pd.DataFrame:
    cats = ZONES + ACTIONS
    if sp.empty:
        pg["match_zone"] = 1.0
        pg["match_action"] = 1.0
        pg["shot_sample"] = 0.0
        for z in ZONES:
            pg[f"share_{z}"] = np.nan
        pg["assisted_share"] = np.nan
        return pg
    sp = sp.copy()
    sp["start_time"] = pd.to_datetime(sp["game_date"], utc=True)
    att = sp.pivot_table(index=["game_id", "player_id"], columns="category", values="attempts", aggfunc="sum").fillna(0)
    asd = sp[sp["category"].isin(ZONES)].groupby(["game_id", "player_id"])[["assisted", "makes"]].sum()
    att = att.join(asd, how="left").fillna(0).reset_index()
    for c in cats:
        if c not in att.columns:
            att[c] = 0.0
    pg = pg.merge(att[["game_id", "player_id", "assisted", "makes"] + cats], on=["game_id", "player_id"], how="left")
    for c in cats + ["assisted", "makes"]:
        pg[c] = pg[c].fillna(0)
    grp = pg["player_id"].to_numpy()
    tot = decayed_prev_sum(pg[ZONES].sum(axis=1).to_numpy(float), grp, 30)
    pg["shot_sample"] = tot
    for c in cats:
        pg[f"share_{c}"] = decayed_prev_sum(pg[c].to_numpy(float), grp, 30) / np.maximum(tot, 1e-9)
    pg["assisted_share"] = decayed_prev_sum(pg["assisted"].to_numpy(float), grp, 30) / np.maximum(
        decayed_prev_sum(pg["makes"].to_numpy(float), grp, 30), 1e-9
    )
    pg = pg.drop(columns=cats + ["assisted", "makes"])

    # Defensa: puntos por intento permitidos por categoría (a fecha)
    d = sp.groupby(["game_id", "opp_id", "category", "start_time"])[["attempts", "points"]].sum().reset_index()
    keys = pg[["game_id", "opp_id", "start_time"]].drop_duplicates(["game_id", "opp_id"])
    full = keys.assign(_k=1).merge(pd.DataFrame({"category": cats, "_k": 1}), on="_k").drop(columns="_k")
    d = full.merge(d, on=["game_id", "opp_id", "category", "start_time"], how="left").fillna({"attempts": 0, "points": 0})
    d = d.sort_values(["opp_id", "category", "start_time"]).reset_index(drop=True)
    g = (d["opp_id"].astype(str) + "|" + d["category"]).to_numpy()
    d["A"] = decayed_prev_sum(d["attempts"].to_numpy(float), g, 40)
    d["P"] = decayed_prev_sum(d["points"].to_numpy(float), g, 40)
    lg = d.groupby(["category", "start_time"])[["attempts", "points"]].sum().reset_index().sort_values("start_time")
    lg["cA"] = lg.groupby("category")["attempts"].cumsum() - lg["attempts"]
    lg["cP"] = lg.groupby("category")["points"].cumsum() - lg["points"]
    d = d.merge(lg[["category", "start_time", "cA", "cP"]], on=["category", "start_time"], how="left")
    # tiempos futuros: usar totales
    tot_cat = sp.groupby("category")[["attempts", "points"]].sum()
    miss = d["cA"].isna() | (d["start_time"] > sp["start_time"].max())
    d.loc[miss, "cA"] = d.loc[miss, "category"].map(tot_cat["attempts"]).fillna(0)
    d.loc[miss, "cP"] = d.loc[miss, "category"].map(tot_cat["points"]).fillna(0)
    lgppa = d["cP"] / np.maximum(d["cA"], 1)
    K = 150.0
    d["rel"] = ((d["P"] + K * lgppa) / (d["A"] + K)) / np.maximum(lgppa, 1e-9)
    rel = d.pivot_table(index=["game_id", "opp_id"], columns="category", values="rel").reset_index()
    rel.columns = ["game_id", "opp_id"] + [f"rel_{c}" for c in rel.columns[2:]]
    pg = pg.merge(rel, on=["game_id", "opp_id"], how="left")
    mz = np.zeros(len(pg))
    for z in ZONES:
        mz += pg[f"share_{z}"].fillna(0).to_numpy() * pg.get(f"rel_{z}", pd.Series(1.0, index=pg.index)).fillna(1).to_numpy()
    zs = pg[[f"share_{z}" for z in ZONES]].fillna(0).sum(axis=1).to_numpy()
    pg["match_zone"] = np.where(zs > 0.5, mz / np.maximum(zs, 1e-9), 1.0)
    ma = np.ones(len(pg))
    for a in ACTIONS:
        ma += pg[f"share_{a}"].fillna(0).to_numpy() * (pg.get(f"rel_{a}", pd.Series(1.0, index=pg.index)).fillna(1).to_numpy() - 1)
    pg["match_action"] = ma

    # Ofensiva rival: frecuencia de ataques al aro (para tapones) relativa a la liga, a fecha
    o = sp[sp["category"].isin(ZONES)].groupby(["game_id", "team_id", "start_time"]).apply(
        lambda x: pd.Series({"rim": x.loc[x["category"].isin(["rim", "paint"]), "attempts"].sum(), "all": x["attempts"].sum()}),
        include_groups=False,
    ).reset_index()
    tk = pg[["game_id", "team_id", "start_time"]].drop_duplicates(["game_id", "team_id"])
    o = tk.merge(o, on=["game_id", "team_id", "start_time"], how="left").fillna({"rim": 0, "all": 0})
    o = o.sort_values(["team_id", "start_time"]).reset_index(drop=True)
    tgp = o["team_id"].astype(str).to_numpy()
    o["R"] = decayed_prev_sum(o["rim"].to_numpy(float), tgp, 25)
    o["A"] = decayed_prev_sum(o["all"].to_numpy(float), tgp, 25)
    lg_rate = o["rim"].sum() / max(o["all"].sum(), 1)
    o["op_rim_rate"] = ((o["R"] + 400 * lg_rate) / (o["A"] + 400)) / lg_rate
    pg = pg.merge(o[["game_id", "team_id", "op_rim_rate"]].rename(columns={"team_id": "opp_id"}),
                  on=["game_id", "opp_id"], how="left")
    pg["op_rim_rate"] = pg["op_rim_rate"].fillna(1.0)
    return pg


def _teammate_features(pg: pd.DataFrame) -> pd.DataFrame:
    """Producción reciente de compañeros ausentes (vacante) y de compañeros que regresan."""
    pg = pg.copy()
    g = pg["S20_g"].to_numpy()
    for c in ("pts", "ast", "oreb", "dreb", "tpm", "minutes", "fga"):
        col = "S20_min" if c == "minutes" else f"S20_{c}"
        pg[f"avg_{c}"] = np.where(g > 0.5, pg[col] / np.maximum(g, 1e-9), 0.0)
    share = pg["played_share10"].fillna(0).clip(0, 1)
    absent = (~pg["played"]).astype(float)
    if "play_prob" in pg.columns:
        pp = pg["play_prob"].fillna(1.0)
        absent = np.where(pg["synthetic"].astype(bool), 1 - pp, absent)
        absent = pd.Series(absent, index=pg.index)
    present = 1 - absent
    cols_v, cols_r = [], []
    for c in ("pts", "ast", "oreb", "dreb", "tpm", "minutes", "fga"):
        pg[f"_vac_{c}"] = pg[f"avg_{c}"] * share * absent
        pg[f"_ret_{c}"] = pg[f"avg_{c}"] * (1 - share) * present * (pg["S20_g"] >= 5)
        pg[f"_tot_{c}"] = pg[f"avg_{c}"] * share
        cols_v.append(f"_vac_{c}")
        cols_r.append(f"_ret_{c}")
    # vacante por grupo de posición (minutos)
    for pgp in POS_GROUPS:
        m = (pg["pos_g"] == pgp).astype(float)
        pg[f"_vacmin_{pgp}"] = pg["_vac_minutes"] * m
    agg_cols = cols_v + cols_r + [f"_tot_{c}" for c in ("pts", "ast", "oreb", "dreb", "tpm", "minutes", "fga")] + [
        f"_vacmin_{p}" for p in POS_GROUPS
    ]
    team = pg.groupby(["game_id", "team_id"])[agg_cols].sum().reset_index()
    pg = pg.merge(team, on=["game_id", "team_id"], how="left", suffixes=("", "_team"))
    for c in ("pts", "ast", "oreb", "dreb", "tpm", "minutes", "fga"):
        own_v = pg[f"_vac_{c}"]
        own_r = pg[f"_ret_{c}"]
        tot = np.maximum(pg[f"_tot_{c}_team"], 1e-9)
        pg[f"vac_{c}"] = ((pg[f"_vac_{c}_team"] - own_v) / tot).clip(0, 1.5)
        pg[f"ret_{c}"] = ((pg[f"_ret_{c}_team"] - own_r) / tot).clip(0, 1.5)
    pg["vac_min_samepos"] = 0.0
    for pgp in POS_GROUPS:
        m = pg["pos_g"] == pgp
        pg.loc[m, "vac_min_samepos"] = (pg.loc[m, f"_vacmin_{pgp}_team"] - pg.loc[m, f"_vacmin_{pgp}"]) / 48.0
    drop = [c for c in pg.columns if c.startswith("_")]
    return pg.drop(columns=drop)
