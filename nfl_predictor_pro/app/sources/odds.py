"""Líneas de mercado actuales.

* ESPN (sin clave): línea de apertura y línea actual de las casas que ESPN
  publica para cada partido (hoy, DraftKings). Su endpoint de historial de
  movimientos viene vacío, así que el historial se construye guardando una
  instantánea en cada actualización.
* The Odds API (opcional, varias casas): se activa con la variable de entorno
  NFLPP_ODDS_API_KEY (https://the-odds-api.com, plan gratuito de 500
  consultas al mes). Sin clave, este módulo simplemente no la usa.

Estas líneas sólo alimentan el módulo de mercado; el modelo deportivo es
independiente y no las ve.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

import pandas as pd
import requests

from ..config import HTTP_TIMEOUT, USER_AGENT

ESPN_ODDS_URL = "https://sports.core.api.espn.com/v2/sports/football/leagues/nfl/events/{eid}/competitions/{eid}/odds"
ODDS_API_URL = "https://api.the-odds-api.com/v4/sports/americanfootball_nfl/odds"
ODDS_API_KEY = os.environ.get("NFLPP_ODDS_API_KEY", "")

# Nombres de equipos de The Odds API -> abreviatura nflverse
ODDS_API_TEAMS = {
    "Arizona Cardinals": "ARI", "Atlanta Falcons": "ATL", "Baltimore Ravens": "BAL", "Buffalo Bills": "BUF",
    "Carolina Panthers": "CAR", "Chicago Bears": "CHI", "Cincinnati Bengals": "CIN", "Cleveland Browns": "CLE",
    "Dallas Cowboys": "DAL", "Denver Broncos": "DEN", "Detroit Lions": "DET", "Green Bay Packers": "GB",
    "Houston Texans": "HOU", "Indianapolis Colts": "IND", "Jacksonville Jaguars": "JAX", "Kansas City Chiefs": "KC",
    "Las Vegas Raiders": "LV", "Los Angeles Chargers": "LAC", "Los Angeles Rams": "LA", "Miami Dolphins": "MIA",
    "Minnesota Vikings": "MIN", "New England Patriots": "NE", "New Orleans Saints": "NO", "New York Giants": "NYG",
    "New York Jets": "NYJ", "Philadelphia Eagles": "PHI", "Pittsburgh Steelers": "PIT", "San Francisco 49ers": "SF",
    "Seattle Seahawks": "SEA", "Tampa Bay Buccaneers": "TB", "Tennessee Titans": "TEN", "Washington Commanders": "WAS",
}


def _american(x) -> float | None:
    try:
        v = str(x).replace("+", "").strip()
        return None if v in ("", "None", "nan", "OFF", "EVEN") else float(v)
    except (TypeError, ValueError):
        return None


def espn_game_odds(espn_event_id: int | str) -> list[dict]:
    """Apertura y línea actual por casa para un partido. Spread desde la perspectiva del local."""
    r = requests.get(ESPN_ODDS_URL.format(eid=espn_event_id), timeout=HTTP_TIMEOUT, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    out = []
    for it in r.json().get("items", []):
        home, away = it.get("homeTeamOdds") or {}, it.get("awayTeamOdds") or {}
        ho, ao = home.get("open") or {}, away.get("open") or {}
        hc, ac = home.get("current") or {}, away.get("current") or {}
        tot = it.get("open") or {}
        out.append({
            "provider": (it.get("provider") or {}).get("name"),
            "spread_home": it.get("spread"),  # negativo = local favorito (convención ESPN)
            "total": it.get("overUnder"),
            "ml_home": _american((hc.get("moneyLine") or {}).get("american")) or home.get("moneyLine"),
            "ml_away": _american((ac.get("moneyLine") or {}).get("american")) or away.get("moneyLine"),
            "open_spread_home": _american((ho.get("pointSpread") or {}).get("american")),
            "open_ml_home": _american((ho.get("moneyLine") or {}).get("american")),
            "open_ml_away": _american((ao.get("moneyLine") or {}).get("american")),
            "open_total": _american((tot.get("total") or {}).get("american")),
        })
    return out


def espn_snapshots(schedule: pd.DataFrame, days_ahead: float = 9) -> pd.DataFrame:
    """Instantánea de líneas ESPN para los partidos de los próximos días."""
    from ..context import kickoff_utc
    now = datetime.now(timezone.utc)
    rows = []
    pending = schedule[schedule["home_score"].isna() & schedule["espn"].notna()]
    for g in pending.itertuples(index=False):
        ko = kickoff_utc(g.gameday, g.gametime)
        if ko is None or not (0 <= (ko - now).total_seconds() / 86400 <= days_ahead):
            continue
        try:
            items = espn_game_odds(int(g.espn))
        except (requests.RequestException, ValueError):
            continue
        for it in items:
            rows.append({"game_id": g.game_id, "fetched_at": now.replace(microsecond=0).isoformat(), "source": "ESPN", **it})
    return pd.DataFrame(rows)


def odds_api_snapshots() -> pd.DataFrame:
    """Varias casas vía The Odds API (requiere NFLPP_ODDS_API_KEY). Vacío si no hay clave."""
    if not ODDS_API_KEY:
        return pd.DataFrame()
    params = {"apiKey": ODDS_API_KEY, "regions": "us", "markets": "h2h,spreads,totals", "oddsFormat": "american"}
    r = requests.get(ODDS_API_URL, params=params, timeout=HTTP_TIMEOUT, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    rows = []
    for ev in r.json():
        home, away = ODDS_API_TEAMS.get(ev.get("home_team")), ODDS_API_TEAMS.get(ev.get("away_team"))
        for bk in ev.get("bookmakers", []):
            row = {"home": home, "away": away, "commence_time": ev.get("commence_time"), "provider": bk.get("title"),
                   "fetched_at": now, "source": "The Odds API"}
            for m in bk.get("markets", []):
                oc = {o.get("name"): o for o in m.get("outcomes", [])}
                if m.get("key") == "h2h":
                    row["ml_home"] = (oc.get(ev.get("home_team")) or {}).get("price")
                    row["ml_away"] = (oc.get(ev.get("away_team")) or {}).get("price")
                elif m.get("key") == "spreads":
                    row["spread_home"] = (oc.get(ev.get("home_team")) or {}).get("point")
                elif m.get("key") == "totals":
                    row["total"] = (oc.get("Over") or {}).get("point")
            rows.append(row)
    return pd.DataFrame(rows)
