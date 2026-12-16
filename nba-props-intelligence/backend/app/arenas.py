"""Datos geográficos estáticos de las sedes (para viajes, zona horaria y altitud).

Coordenadas aproximadas de cada pabellón; zona horaria IANA; altitud en metros.
Clave: id de equipo de ESPN.
"""
from __future__ import annotations

import math

ARENAS: dict[str, dict] = {
    "1": {"abbr": "ATL", "lat": 33.757, "lon": -84.396, "tz": "America/New_York", "alt": 320},
    "2": {"abbr": "BOS", "lat": 42.366, "lon": -71.062, "tz": "America/New_York", "alt": 10},
    "17": {"abbr": "BKN", "lat": 40.683, "lon": -73.976, "tz": "America/New_York", "alt": 10},
    "30": {"abbr": "CHA", "lat": 35.225, "lon": -80.839, "tz": "America/New_York", "alt": 229},
    "4": {"abbr": "CHI", "lat": 41.881, "lon": -87.674, "tz": "America/Chicago", "alt": 181},
    "5": {"abbr": "CLE", "lat": 41.496, "lon": -81.688, "tz": "America/New_York", "alt": 199},
    "6": {"abbr": "DAL", "lat": 32.790, "lon": -96.810, "tz": "America/Chicago", "alt": 131},
    "7": {"abbr": "DEN", "lat": 39.749, "lon": -105.008, "tz": "America/Denver", "alt": 1609},
    "8": {"abbr": "DET", "lat": 42.341, "lon": -83.055, "tz": "America/New_York", "alt": 183},
    "9": {"abbr": "GS", "lat": 37.768, "lon": -122.388, "tz": "America/Los_Angeles", "alt": 5},
    "10": {"abbr": "HOU", "lat": 29.751, "lon": -95.362, "tz": "America/Chicago", "alt": 15},
    "11": {"abbr": "IND", "lat": 39.764, "lon": -86.156, "tz": "America/Indiana/Indianapolis", "alt": 218},
    "12": {"abbr": "LAC", "lat": 33.945, "lon": -118.341, "tz": "America/Los_Angeles", "alt": 30},
    "13": {"abbr": "LAL", "lat": 34.043, "lon": -118.267, "tz": "America/Los_Angeles", "alt": 80},
    "29": {"abbr": "MEM", "lat": 35.138, "lon": -90.051, "tz": "America/Chicago", "alt": 85},
    "14": {"abbr": "MIA", "lat": 25.781, "lon": -80.188, "tz": "America/New_York", "alt": 2},
    "15": {"abbr": "MIL", "lat": 43.045, "lon": -87.917, "tz": "America/Chicago", "alt": 188},
    "16": {"abbr": "MIN", "lat": 44.980, "lon": -93.276, "tz": "America/Chicago", "alt": 256},
    "3": {"abbr": "NO", "lat": 29.949, "lon": -90.082, "tz": "America/Chicago", "alt": 2},
    "18": {"abbr": "NY", "lat": 40.751, "lon": -73.994, "tz": "America/New_York", "alt": 10},
    "25": {"abbr": "OKC", "lat": 35.463, "lon": -97.515, "tz": "America/Chicago", "alt": 366},
    "19": {"abbr": "ORL", "lat": 28.539, "lon": -81.384, "tz": "America/New_York", "alt": 30},
    "20": {"abbr": "PHI", "lat": 39.901, "lon": -75.172, "tz": "America/New_York", "alt": 12},
    "21": {"abbr": "PHX", "lat": 33.446, "lon": -112.071, "tz": "America/Phoenix", "alt": 331},
    "22": {"abbr": "POR", "lat": 45.532, "lon": -122.667, "tz": "America/Los_Angeles", "alt": 15},
    "23": {"abbr": "SAC", "lat": 38.580, "lon": -121.500, "tz": "America/Los_Angeles", "alt": 9},
    "24": {"abbr": "SA", "lat": 29.427, "lon": -98.437, "tz": "America/Chicago", "alt": 198},
    "28": {"abbr": "TOR", "lat": 43.643, "lon": -79.379, "tz": "America/Toronto", "alt": 76},
    "26": {"abbr": "UTAH", "lat": 40.768, "lon": -111.901, "tz": "America/Denver", "alt": 1288},
    "27": {"abbr": "WSH", "lat": 38.898, "lon": -77.021, "tz": "America/New_York", "alt": 20},
}

# Desfase UTC estándar en invierno (la temporada regular transcurre casi entera en horario estándar).
TZ_OFFSET = {
    "America/New_York": -5,
    "America/Toronto": -5,
    "America/Indiana/Indianapolis": -5,
    "America/Chicago": -6,
    "America/Denver": -7,
    "America/Phoenix": -7,
    "America/Los_Angeles": -8,
}

HIGH_ALTITUDE_M = 1000


def haversine_km(a: str, b: str) -> float:
    if a not in ARENAS or b not in ARENAS or a == b:
        return 0.0
    p1, p2 = ARENAS[a], ARENAS[b]
    r = 6371.0
    la1, la2 = math.radians(p1["lat"]), math.radians(p2["lat"])
    dla = la2 - la1
    dlo = math.radians(p2["lon"] - p1["lon"])
    h = math.sin(dla / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin(dlo / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def tz_shift(a: str, b: str) -> int:
    """Horas de cambio de zona horaria al ir de la sede a a la sede b (positivo = hacia el este)."""
    if a not in ARENAS or b not in ARENAS:
        return 0
    return TZ_OFFSET[ARENAS[b]["tz"]] - TZ_OFFSET[ARENAS[a]["tz"]]


def altitude(team_id: str) -> int:
    return ARENAS.get(team_id, {}).get("alt", 0)
