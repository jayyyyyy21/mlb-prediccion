"""Cuotas históricas de cierre de ligas domésticas (football-data.co.uk, CSV público).

Se usan para:
1. Medir el modelo contra el mercado con miles de partidos (no solo los pocos
   partidos europeos con cuotas en ESPN).
2. Estimar el peso de la combinación modelo + mercado y la recalibración.

Preferencia de cuotas: cierre de Pinnacle (PSC*) → media de cierre (AvgC*) →
cierre de Bet365 (B365C*). Más/menos 2,5: PC>2.5 → AvgC>2.5.
Los nombres de equipos de la fuente se emparejan con los de ESPN por fecha y
similitud, con votación por mayoría a lo largo de la temporada.
"""
from __future__ import annotations

import csv
import difflib
import io
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta

import httpx

SOURCE = "football-data.co.uk"

# liga ESPN -> (formato, código)
LEAGUES = {
    "eng.1": ("main", "E0"), "esp.1": ("main", "SP1"), "ita.1": ("main", "I1"), "ger.1": ("main", "D1"),
    "fra.1": ("main", "F1"), "ned.1": ("main", "N1"), "por.1": ("main", "P1"), "tur.1": ("main", "T1"),
    "bel.1": ("main", "B1"), "gre.1": ("main", "G1"), "sco.1": ("main", "SC0"),
    "aut.1": ("new", "AUT"), "nor.1": ("new", "NOR"), "sui.1": ("new", "SWZ"), "den.1": ("new", "DNK"),
}


def _f(row: dict, *keys: str) -> float | None:
    for k in keys:
        v = row.get(k)
        try:
            if v not in (None, ""):
                x = float(v)
                if x > 1.0:
                    return x
        except ValueError:
            pass
    return None


def _date(s: str) -> datetime | None:
    for fmt in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(s.strip(), fmt)
        except ValueError:
            pass
    return None


def _odds(row: dict) -> dict | None:
    for h, d, a, label in (("PSCH", "PSCD", "PSCA", "Pinnacle cierre"), ("AvgCH", "AvgCD", "AvgCA", "media cierre"),
                           ("B365CH", "B365CD", "B365CA", "Bet365 cierre"), ("PSH", "PSD", "PSA", "Pinnacle"),
                           ("AvgH", "AvgD", "AvgA", "media")):
        oh, od, oa = _f(row, h), _f(row, d), _f(row, a)
        if oh and od and oa:
            out = {"home": oh, "draw": od, "away": oa, "provider": label, "source": SOURCE}
            ov, un = _f(row, "PC>2.5", "AvgC>2.5", "P>2.5", "Avg>2.5"), _f(row, "PC<2.5", "AvgC<2.5", "P<2.5", "Avg<2.5")
            if ov and un:
                out.update(total_line=2.5, over=ov, under=un)
            return out
    return None


def fetch_rows(league: str, seasons: list[int], client: httpx.Client) -> list[dict]:
    """Filas {date, home, away, hg, ag, odds} de la liga para las temporadas (año de inicio)."""
    fmt, code = LEAGUES[league]
    texts = []
    if fmt == "main":
        for y in seasons:
            url = f"https://www.football-data.co.uk/mmz4281/{y % 100:02d}{(y + 1) % 100:02d}/{code}.csv"
            r = client.get(url)
            if r.status_code == 200:
                texts.append(r.content.decode("utf-8-sig", errors="replace"))
    else:
        r = client.get(f"https://www.football-data.co.uk/new/{code}.csv")
        if r.status_code == 200:
            texts.append(r.content.decode("utf-8-sig", errors="replace"))
    out = []
    first = datetime(min(seasons), 7, 1)
    for t in texts:
        for row in csv.DictReader(io.StringIO(t)):
            d = _date(row.get("Date", ""))
            home = row.get("HomeTeam") or row.get("Home")
            away = row.get("AwayTeam") or row.get("Away")
            if not d or not home or not away or d < first:
                continue
            o = _odds(row)
            if o:
                out.append({"date": d, "home": home.strip(), "away": away.strip(), "odds": o})
    return out


def _n(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    stop = {"fc", "cf", "sc", "ac", "afc", "fk", "sk", "kv", "rc", "cd", "ud", "sv", "vfl", "vfb", "tsg", "the", "de", "1"}
    return " ".join(w for w in s.split() if w not in stop)


def _sim(a: str, b: str) -> float:
    a, b = _n(a), _n(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    r = difflib.SequenceMatcher(None, a, b).ratio()
    ta, tb = a.split(), b.split()
    # prefijos: "man united" ~ "manchester united", "ath madrid" ~ "atletico madrid"
    pref = sum(1 for x in ta if any(y.startswith(x) or x.startswith(y) for y in tb)) / max(len(ta), len(tb))
    return max(r, pref)


def match_to_espn(rows: list[dict], espn: list[tuple]) -> dict[str, dict]:
    """espn: lista de (match_id, kickoff, home_id, away_id, home_name, away_name).
    Devuelve {match_id: odds}. Votación por mayoría para el mapa nombre→equipo."""
    by_day = defaultdict(list)
    for e in espn:
        by_day[e[1].date()].append(e)
    votes: dict[str, Counter] = defaultdict(Counter)
    cand_for_row = []
    for r in rows:
        cands = []
        for dd in (-1, 0, 1):
            cands.extend(by_day.get((r["date"] + timedelta(days=dd)).date(), []))
        best, best_s = None, 0.0
        for e in cands:
            s = _sim(r["home"], e[4]) + _sim(r["away"], e[5])
            if s > best_s:
                best, best_s = e, s
        cand_for_row.append(cands)
        if best and best_s >= 1.2:
            votes[r["home"]][best[2]] += 1
            votes[r["away"]][best[3]] += 1
    name_map = {k: c.most_common(1)[0][0] for k, c in votes.items() if c}
    out = {}
    for r, cands in zip(rows, cand_for_row):
        h, a = name_map.get(r["home"]), name_map.get(r["away"])
        if not h or not a:
            continue
        for e in cands:
            if e[2] == h and e[3] == a:
                out[e[0]] = r["odds"]
                break
    return out
