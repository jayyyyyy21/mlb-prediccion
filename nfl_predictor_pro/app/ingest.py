"""Actualización de datos: descarga, agregación y guardado en la base de datos."""
from __future__ import annotations

import logging

import pandas as pd

from . import db, weather_effect
from .config import CURRENT_SEASON, FIRST_SEASON
from .features import player_game_stats, qb_game_stats, team_game_stats
from .sources import espn, nflverse, odds

log = logging.getLogger(__name__)


def _season_stats(season: int, max_age: float | None) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    pbp = nflverse.pbp(season, max_age)
    ftn = nflverse.ftn_charting(season, max_age)
    players = player_game_stats(pbp)
    players["season"] = season
    db.write_df(weather_effect.game_weather_from_pbp(pbp, season), "game_weather", replace_where=("season", [season]))
    return team_game_stats(pbp, ftn), qb_game_stats(pbp), players


def update_all(seasons: list[int] | None = None, refresh_hours: float = 3) -> dict:
    """Actualiza todas las fuentes. Temporadas pasadas se descargan una sola vez."""
    report: dict[str, str] = {}
    seasons = seasons or list(range(FIRST_SEASON, CURRENT_SEASON + 1))

    sched = nflverse.schedules(refresh_hours)
    db.write_df(sched, "schedule")
    db.mark_source("nflverse_schedules", len(sched))
    report["calendario"] = f"{len(sched)} partidos"

    teams = nflverse.teams()
    db.write_df(teams, "teams")
    db.mark_source("nflverse_teams", len(teams))

    if not db.table_exists("game_weather"):
        n = weather_effect.backfill(seasons)
        report["clima_historico"] = f"{n} partidos"
    have = set()
    # Se reprocesa todo si faltan las columnas/tablas añadidas en la versión 2.
    if db.table_exists("team_stats") and db.table_exists("player_games") and \
            "st_epa" in db.read_df("SELECT * FROM team_stats LIMIT 1").columns:
        have = set(db.read_df("SELECT DISTINCT season FROM team_stats")["season"].astype(int))
    for season in seasons:
        is_current = season == CURRENT_SEASON
        if season in have and not is_current:
            continue
        try:
            stats, qbs, plyr = _season_stats(season, refresh_hours if is_current else None)
        except Exception as exc:  # una temporada sin datos no debe tumbar la actualización
            log.warning("pbp %s: %s", season, exc)
            report[f"pbp_{season}"] = f"error: {exc}"
            db.mark_source(f"nflverse_pbp_{season}", 0, "error", str(exc))
            continue
        stats["season"] = season
        db.write_df(stats, "team_stats", replace_where=("season", [season]))
        db.write_df(qbs, "qb_games", replace_where=("season", [season]))
        db.write_df(plyr, "player_games", replace_where=("season", [season]))
        db.mark_source(f"nflverse_pbp_{season}", len(stats))
        report[f"pbp_{season}"] = f"{len(stats)} filas equipo-partido"

    # Lesiones y snaps de todas las temporadas: la actual se refresca; las pasadas se
    # descargan una vez (sirven para calibrar el impacto de las bajas con historia).
    season = CURRENT_SEASON
    inj_frames, snap_frames = [], []
    for sz in seasons:
        age = refresh_hours if sz == CURRENT_SEASON else None
        i = nflverse.injuries(sz, age)
        if i is not None:
            inj_frames.append(i)
        sn = nflverse.snap_counts(sz, age)
        if sn is not None:
            snap_frames.append(sn)
    if inj_frames:
        inj = pd.concat(inj_frames, ignore_index=True)
        cur = inj[inj["season"] == CURRENT_SEASON]
        db.write_df(inj, "injuries_official")
        db.mark_source("nfl_injury_report", len(inj), message=(
            f"Reporte oficial NFL (vía nflverse), {inj['season'].min()}-{inj['season'].max()}; "
            f"temporada actual hasta semana {int(cur['week'].max()) if len(cur) else 0}"))
        report["lesiones_oficiales"] = f"{len(inj)} registros"
    else:
        db.mark_source("nfl_injury_report", 0, "error", "No disponible")
    if snap_frames:
        snaps = pd.concat(snap_frames, ignore_index=True)
        db.write_df(snaps, "snaps")
        db.mark_source("nflverse_snap_counts", len(snaps))
    pl = nflverse.players()
    if pl is not None:
        db.write_df(pl, "players_map")
        db.mark_source("nflverse_players", len(pl))
    rost = nflverse.weekly_rosters(season, refresh_hours)
    if rost is not None:
        db.write_df(rost, "rosters")
        db.mark_source("nflverse_rosters", len(rost))
    try:
        ei = espn.injuries()
        db.write_df(ei, "injuries_espn")
        db.mark_source("espn_injuries", len(ei), message="Estado actual (ESPN)")
        report["lesiones_espn"] = f"{len(ei)} registros"
    except Exception as exc:
        db.mark_source("espn_injuries", 0, "error", str(exc))
        report["lesiones_espn"] = f"error: {exc}"
    try:
        dc = espn.depth_chart_qbs()
        if rost is not None and len(dc):  # vincular con el id de nflverse (gsis) vía roster
            ids = rost[rost["espn_id"].notna()].drop_duplicates("espn_id", keep="last")
            key = ids["espn_id"].astype(str).str.replace(r"\.0$", "", regex=True)
            dc["gsis_id"] = dc["espn_id"].map(dict(zip(key, ids["gsis_id"])))
        else:
            dc["gsis_id"] = None
        dc["fetched_at"] = db.utcnow()
        db.write_df(dc, "depth_qb")
        db.mark_source("espn_depth_chart", len(dc), message=f"Orden de QBs de {dc['team'].nunique()} equipos (ESPN)")
        report["depth_chart_qb"] = f"{dc['team'].nunique()} equipos"
    except Exception as exc:
        db.mark_source("espn_depth_chart", 0, "error", str(exc))
        report["depth_chart_qb"] = f"error: {exc}"
    # Mercado (tablas aparte; el modelo deportivo no las usa).
    try:
        ml = nflverse.market_lines(refresh_hours)
        db.write_df(ml, "market_lines")
        db.mark_source("nflverse_lines", len(ml), message="Líneas de consenso; de cierre en partidos jugados")
    except Exception as exc:
        db.mark_source("nflverse_lines", 0, "error", str(exc))
    try:
        snap = odds.espn_snapshots(sched)
        extra = odds.odds_api_snapshots()
        if len(extra):
            pending = sched[sched["home_score"].isna()][["game_id", "home_team", "away_team"]]
            extra = extra.merge(pending, left_on=["home", "away"], right_on=["home_team", "away_team"], how="inner")
            extra = extra.drop(columns=["home", "away", "home_team", "away_team", "commence_time"])
            snap = pd.concat([snap, extra], ignore_index=True)
        if len(snap):
            db.append_df(snap, "market_snapshots")
        books = sorted(snap["provider"].dropna().unique()) if len(snap) else []
        db.mark_source("market_snapshots", len(snap), message=(
            f"Casas: {', '.join(books) or 'ninguna'}" + ("" if odds.ODDS_API_KEY else
            " · The Odds API desactivada (sin NFLPP_ODDS_API_KEY)")))
        report["mercado"] = f"{len(snap)} líneas ({', '.join(books)})"
    except Exception as exc:
        db.mark_source("market_snapshots", 0, "error", str(exc))
        report["mercado"] = f"error: {exc}"
    db.kv_set("last_update", db.utcnow())
    return report
