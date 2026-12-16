"""Ingesta: calendario, boxscores, perfiles de tiro (jugada a jugada) y reporte de lesiones."""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, update

from .config import settings
from .db import Game, InjuryEntry, Player, PlayerGame, SessionLocal, ShotProfile, Team, TeamGame, utcnow
from .sources import espn

log = logging.getLogger(__name__)
ET = ZoneInfo(settings.timezone)


def parse_dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


# ---------------------------------------------------------------- equipos y calendario
def sync_teams() -> int:
    rows = espn.teams()
    with SessionLocal() as s:
        for t in rows:
            obj = s.get(Team, t["id"]) or Team(id=t["id"])
            obj.abbr = t["abbreviation"]
            obj.name = t["displayName"]
            obj.logo = (t.get("logos") or [{}])[0].get("href")
            obj.color = t.get("color")
            s.merge(obj)
        s.commit()
    return len(rows)


def sync_schedule(day: date) -> list[str]:
    """Inserta/actualiza los partidos de la jornada `day` (fecha ET). Devuelve los ids."""
    sb = espn.scoreboard(day)
    ids = []
    with SessionLocal() as s:
        for e in sb.get("events", []):
            c = e["competitions"][0]
            season = e.get("season", {})
            home = next(t for t in c["competitors"] if t["homeAway"] == "home")
            away = next(t for t in c["competitors"] if t["homeAway"] == "away")
            g = s.get(Game, e["id"]) or Game(id=e["id"], boxscore_ingested=False)
            g.season = season.get("year", 0)
            g.season_type = season.get("type", 2)
            g.start_time = parse_dt(e["date"])
            g.local_date = day.isoformat()
            g.home_id = home["team"]["id"]
            g.away_id = away["team"]["id"]
            g.status = c["status"]["type"]["name"]
            g.home_score = int(home.get("score") or 0) if g.status == "STATUS_FINAL" else None
            g.away_score = int(away.get("score") or 0) if g.status == "STATUS_FINAL" else None
            g.venue = (c.get("venue") or {}).get("fullName")
            g.neutral_site = bool(c.get("neutralSite"))
            g.updated_at = utcnow()
            s.merge(g)
            ids.append(e["id"])
        s.commit()
    return ids


# ---------------------------------------------------------------- boxscore
def _int(x) -> int:
    try:
        return int(x)
    except (TypeError, ValueError):
        return 0


def _made_att(x: str) -> tuple[int, int]:
    if not x or "-" not in x:
        return 0, 0
    a, b = x.split("-", 1)
    return _int(a), _int(b)


def _minutes(x: str) -> float:
    if not x or x in ("--", "0"):
        return 0.0
    if ":" in x:
        m, sec = x.split(":")
        return _int(m) + _int(sec) / 60
    try:
        return float(x)
    except ValueError:
        return 0.0


DIST_RE = re.compile(r"(\d+)-foot")


def classify_shot(type_text: str, text: str, points_attempted: int) -> tuple[str, list[str]]:
    """Devuelve (zona exclusiva, etiquetas de acción) para un intento de campo.

    Zonas: rim, paint, mid, three_cs (tiro de 3 sin bote previo, aproximado), three_pu (3 tras bote).
    Acciones: act_drive, act_cut, act_post, act_putback, act_pullup2.
    Es una aproximación basada en las descripciones de ESPN, no un dato de Synergy.
    """
    t = type_text.lower()
    m = DIST_RE.search(text or "")
    dist = int(m.group(1)) if m else None
    acts: list[str] = []
    if "driving" in t:
        acts.append("act_drive")
    if "cutting" in t or "alley oop" in t:
        acts.append("act_cut")
    if "putback" in t or "tip" in t:
        acts.append("act_putback")
    if points_attempted == 3:
        pu = any(k in t for k in ("pullup", "step back", "driving", "running pull"))
        return ("three_pu" if pu else "three_cs"), acts
    if any(k in t for k in ("hook", "turnaround", "post", "fade away")) and (dist is None or dist <= 15):
        acts.append("act_post")
    if "pullup" in t or "step back" in t:
        acts.append("act_pullup2")
    rimish = any(k in t for k in ("layup", "dunk", "tip", "alley oop", "finger roll"))
    if rimish or (dist is not None and dist <= 4):
        return "rim", acts
    if dist is None or dist <= 14:
        return "paint", acts
    return "mid", acts


def _team_stat(stats: list[dict], name: str) -> str:
    for st in stats:
        if st.get("name") == name:
            return st.get("displayValue", "0")
    return "0"


def ingest_game(event_id: str, force: bool = False) -> bool:
    with SessionLocal() as s:
        g = s.get(Game, event_id)
        if g is None:
            return False
        if g.boxscore_ingested and not force:
            return True
    data = espn.summary(event_id)
    comp = data.get("header", {}).get("competitions", [{}])[0]
    status = comp.get("status", {}).get("type", {}).get("name")
    if status != "STATUS_FINAL":
        return False
    box = data.get("boxscore", {})
    if not box.get("players"):
        return False
    plays = data.get("plays", [])
    periods = max([p.get("period", {}).get("number", 4) for p in plays] or [4])

    with SessionLocal() as s:
        g = s.get(Game, event_id)
        gdate = g.start_time
        team_side = {g.home_id: True, g.away_id: False}
        opp_of = {g.home_id: g.away_id, g.away_id: g.home_id}
        for comp_t in comp.get("competitors", []):
            if comp_t.get("homeAway") == "home":
                g.home_score = _int(comp_t.get("score"))
            else:
                g.away_score = _int(comp_t.get("score"))
        g.periods = periods
        g.status = status
        s.execute(delete(PlayerGame).where(PlayerGame.game_id == event_id))
        s.execute(delete(TeamGame).where(TeamGame.game_id == event_id))
        s.execute(delete(ShotProfile).where(ShotProfile.game_id == event_id))

        team_tot: dict[str, dict] = {}
        for tb in box.get("teams", []):
            tid = tb["team"]["id"]
            st = tb.get("statistics", [])
            fgm, fga = _made_att(_team_stat(st, "fieldGoalsMade-fieldGoalsAttempted"))
            tpm, tpa = _made_att(_team_stat(st, "threePointFieldGoalsMade-threePointFieldGoalsAttempted"))
            ftm, fta = _made_att(_team_stat(st, "freeThrowsMade-freeThrowsAttempted"))
            team_tot[tid] = dict(
                fgm=fgm, fga=fga, tpm=tpm, tpa=tpa, ftm=ftm, fta=fta,
                oreb=_int(_team_stat(st, "offensiveRebounds")),
                dreb=_int(_team_stat(st, "defensiveRebounds")),
                reb=_int(_team_stat(st, "totalRebounds")),
                ast=_int(_team_stat(st, "assists")),
                stl=_int(_team_stat(st, "steals")),
                blk=_int(_team_stat(st, "blocks")),
                tov=_int(_team_stat(st, "totalTurnovers")) or _int(_team_stat(st, "turnovers")),
                pf=_int(_team_stat(st, "fouls")),
            )
        poss = {}
        for tid, t in team_tot.items():
            poss[tid] = t["fga"] - t["oreb"] + t["tov"] + 0.44 * t["fta"]
        game_poss = sum(poss.values()) / max(1, len(poss))
        scores = {g.home_id: g.home_score or 0, g.away_id: g.away_score or 0}
        for tid, t in team_tot.items():
            if tid not in team_side:
                continue
            s.add(TeamGame(
                game_id=event_id, team_id=tid, opp_id=opp_of[tid], game_date=gdate, home=team_side[tid],
                pts=scores[tid], opp_pts=scores[opp_of[tid]], possessions=game_poss,
                minutes=240 + 25 * max(0, periods - 4), **t,
            ))

        for tp in box["players"]:
            tid = tp["team"]["id"]
            if tid not in team_side:
                continue
            block = tp["statistics"][0]
            keys = block["keys"]
            for a in block.get("athletes", []):
                ath = a["athlete"]
                pid = ath["id"]
                pos = (ath.get("position") or {}).get("abbreviation")
                s.merge(Player(
                    id=pid, name=ath["displayName"], position=pos, team_id=tid,
                    headshot=(ath.get("headshot") or {}).get("href"), updated_at=utcnow(),
                ))
                vals = dict(zip(keys, a.get("stats") or []))
                dnp = bool(a.get("didNotPlay")) or not a.get("stats")
                fgm, fga = _made_att(vals.get("fieldGoalsMade-fieldGoalsAttempted", ""))
                tpm, tpa = _made_att(vals.get("threePointFieldGoalsMade-threePointFieldGoalsAttempted", ""))
                ftm, fta = _made_att(vals.get("freeThrowsMade-freeThrowsAttempted", ""))
                mins = _minutes(vals.get("minutes", "0"))
                if mins == 0:
                    dnp = True
                s.add(PlayerGame(
                    game_id=event_id, player_id=pid, team_id=tid, opp_id=opp_of[tid], game_date=gdate,
                    home=team_side[tid], starter=bool(a.get("starter")), dnp=dnp,
                    dnp_reason=(a.get("reason") if dnp else None), position=pos, minutes=mins,
                    pts=_int(vals.get("points")), fgm=fgm, fga=fga, tpm=tpm, tpa=tpa, ftm=ftm, fta=fta,
                    reb=_int(vals.get("rebounds")), oreb=_int(vals.get("offensiveRebounds")),
                    dreb=_int(vals.get("defensiveRebounds")), ast=_int(vals.get("assists")),
                    stl=_int(vals.get("steals")), blk=_int(vals.get("blocks")),
                    tov=_int(vals.get("turnovers")), pf=_int(vals.get("fouls")),
                    plus_minus=_int(str(vals.get("plusMinus", "0")).replace("+", "")),
                ))

        # Perfil de tiro desde la jugada a jugada
        agg: dict[tuple[str, str, str], list[int]] = defaultdict(lambda: [0, 0, 0, 0])
        for p in plays:
            if not p.get("shootingPlay"):
                continue
            ttxt = (p.get("type") or {}).get("text", "")
            if ttxt.lower().startswith("free throw"):
                continue
            parts = p.get("participants") or []
            tid = (p.get("team") or {}).get("id")
            if not parts or tid not in team_side:
                continue
            shooter = parts[0]["athlete"]["id"]
            pa = _int(p.get("pointsAttempted")) or 2
            made = bool(p.get("scoringPlay"))
            assisted = 1 if (made and len(parts) > 1 and "assist" in (p.get("text") or "").lower()) else 0
            zone, acts = classify_shot(ttxt, p.get("text", ""), pa)
            for cat in [zone, *acts]:
                v = agg[(shooter, tid, cat)]
                v[0] += 1
                v[1] += int(made)
                v[2] += pa if made else 0
                v[3] += assisted
        for (pid, tid, cat), (att, mk, pts, asd) in agg.items():
            s.add(ShotProfile(
                game_id=event_id, player_id=pid, team_id=tid, opp_id=opp_of[tid], game_date=gdate,
                category=cat, attempts=att, makes=mk, points=pts, assisted=asd,
            ))
        g.boxscore_ingested = True
        g.updated_at = utcnow()
        s.commit()
    return True


def backfill(start: date, end: date, workers: int | None = None) -> dict:
    """Sincroniza calendario e ingiere boxscores finalizados entre start y end (incluidos)."""
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    game_ids: list[str] = []
    errors = 0
    with ThreadPoolExecutor(max_workers=workers or settings.http_concurrency) as ex:
        futs = {ex.submit(sync_schedule, d): d for d in days}
        for f in as_completed(futs):
            try:
                game_ids.extend(f.result())
            except Exception as e:
                errors += 1
                log.warning("calendario %s: %s", futs[f], e)
    with SessionLocal() as s:
        pending = s.scalars(
            select(Game.id).where(
                Game.id.in_(game_ids), Game.status == "STATUS_FINAL", Game.boxscore_ingested.is_(False),
                Game.season_type.in_([2, 3]),
            )
        ).all()
    ok = 0
    with ThreadPoolExecutor(max_workers=workers or settings.http_concurrency) as ex:
        futs = {ex.submit(ingest_game, gid): gid for gid in pending}
        for f in as_completed(futs):
            try:
                ok += int(bool(f.result()))
            except Exception as e:
                errors += 1
                log.warning("boxscore %s: %s", futs[f], e)
    return {"days": len(days), "games_seen": len(game_ids), "ingested": ok, "errors": errors}


# ---------------------------------------------------------------- lesiones
EXCLUDED_STATUSES = {"out", "doubtful", "questionable", "suspension", "suspended", "inactive", "g league", "day-to-day"}


def refresh_injuries() -> int:
    data = espn.injuries()
    now = utcnow()
    rows = []
    for team in data.get("injuries", []):
        tid = str(team.get("id"))
        for inj in team.get("injuries", []):
            ath = inj.get("athlete", {})
            pid = None
            for link in ath.get("links", []):
                m = re.search(r"/id/(\d+)", link.get("href", ""))
                if m:
                    pid = m.group(1)
                    break
            if pid is None:
                continue
            rows.append(InjuryEntry(
                player_id=pid, player_name=ath.get("displayName", "?"), team_id=tid,
                status=inj.get("status", "Unknown"), short_comment=inj.get("shortComment"),
                reported_at=parse_dt(inj["date"]) if inj.get("date") else None, fetched_at=now, is_current=True,
            ))
    with SessionLocal() as s:
        s.execute(update(InjuryEntry).where(InjuryEntry.is_current.is_(True)).values(is_current=False))
        s.add_all(rows)
        s.commit()
    return len(rows)


def today_et() -> date:
    return datetime.now(ET).date()
