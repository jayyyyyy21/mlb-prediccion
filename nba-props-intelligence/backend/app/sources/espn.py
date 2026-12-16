"""Cliente de la API pública de ESPN (marcadores, boxscores, jugada a jugada, lesiones).

Regla del proyecto: los bloques de cuotas/momios que ESPN incluye en sus respuestas
(`odds`, `pickcenter`, `againstTheSpread`, ...) se eliminan al recibir la respuesta y
nunca se guardan ni se usan.
"""
from __future__ import annotations

import gzip
import json
import logging
import time
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from ..config import settings
from ..db import SessionLocal, SourceStatus, utcnow

log = logging.getLogger(__name__)

SITE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
BETTING_KEYS = {"odds", "pickcenter", "againstTheSpread", "predictor", "winprobability", "tickets"}

SOURCES = {
    "espn_scoreboard": f"{SITE}/scoreboard",
    "espn_summary": f"{SITE}/summary",
    "espn_injuries": f"{SITE}/injuries",
    "espn_teams": f"{SITE}/teams",
    "espn_rosters": f"{SITE}/teams/{{id}}/roster",
}


class SourceUnavailable(RuntimeError):
    pass


def strip_betting(obj: Any) -> Any:
    """Elimina recursivamente cualquier bloque de apuestas de una respuesta."""
    if isinstance(obj, dict):
        return {k: strip_betting(v) for k, v in obj.items() if k not in BETTING_KEYS}
    if isinstance(obj, list):
        return [strip_betting(v) for v in obj]
    return obj


def _record_status(name: str, ok: bool, message: str | None = None) -> None:
    try:
        with SessionLocal() as s:
            row = s.get(SourceStatus, name)
            if row is None:
                row = SourceStatus(name=name, url=SOURCES.get(name, name), available=ok)
                s.add(row)
            row.available = ok
            row.last_attempt = utcnow()
            if ok:
                row.last_success = row.last_attempt
                row.message = None
            else:
                row.message = (message or "")[:500]
            s.commit()
    except Exception:  # pragma: no cover - el estado de fuentes nunca debe tumbar la ingesta
        log.exception("no se pudo registrar el estado de la fuente %s", name)


_client: httpx.Client | None = None


def client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(
            timeout=settings.http_timeout,
            headers={"User-Agent": "nba-props-intelligence/1.0", "Accept": "application/json"},
            follow_redirects=True,
        )
    return _client


def get_json(source: str, url: str, params: dict | None = None, retries: int = 4) -> dict:
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            r = client().get(url, params=params)
            if r.status_code == 404:
                raise SourceUnavailable(f"404 en {url}")
            r.raise_for_status()
            data = strip_betting(r.json())
            _record_status(source, True)
            return data
        except SourceUnavailable:
            _record_status(source, False, "recurso no encontrado")
            raise
        except Exception as e:  # red, 5xx, json
            last_err = e
            time.sleep(min(8, 1.5 * 2**attempt))
    _record_status(source, False, str(last_err))
    raise SourceUnavailable(f"{source}: {last_err}")


def scoreboard(day: date) -> dict:
    return get_json("espn_scoreboard", SOURCES["espn_scoreboard"], {"dates": day.strftime("%Y%m%d"), "limit": 50})


def teams() -> list[dict]:
    d = get_json("espn_teams", SOURCES["espn_teams"])
    return [t["team"] for t in d["sports"][0]["leagues"][0]["teams"]]


def roster(team_id: str) -> list[dict]:
    d = get_json("espn_rosters", f"{SITE}/teams/{team_id}/roster")
    return d.get("athletes", [])


def injuries() -> dict:
    return get_json("espn_injuries", SOURCES["espn_injuries"])


def _cache_path(event_id: str) -> Path:
    return settings.raw_cache_dir / f"summary_{event_id}.json.gz"


def summary(event_id: str, use_cache: bool = True) -> dict:
    """Resumen de un partido. Solo se cachea en disco cuando el partido está finalizado."""
    p = _cache_path(event_id)
    if use_cache and p.exists():
        with gzip.open(p, "rt", encoding="utf-8") as f:
            return json.load(f)
    data = get_json("espn_summary", SOURCES["espn_summary"], {"event": event_id})
    keep = {k: data[k] for k in ("boxscore", "header", "gameInfo", "plays", "injuries") if k in data}
    status = (
        keep.get("header", {}).get("competitions", [{}])[0].get("status", {}).get("type", {}).get("name")
    )
    if status == "STATUS_FINAL":
        with gzip.open(p, "wt", encoding="utf-8") as f:
            json.dump(keep, f)
    return keep


def game_link(event_id: str) -> str:
    return f"https://www.espn.com/nba/game/_/gameId/{event_id}"


def player_link(player_id: str) -> str:
    return f"https://www.espn.com/nba/player/_/id/{player_id}"


INJURY_SOURCE_LINK = "https://www.espn.com/nba/injuries"
NBA_OFFICIAL_INJURY_LINK = "https://official.nba.com/"
