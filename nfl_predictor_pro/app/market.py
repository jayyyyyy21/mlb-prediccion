"""Motor de inteligencia de mercado.

* Probabilidad implícita SIN margen de la casa: las probabilidades de los
  moneylines de ambos equipos suman más de 1 (el margen); se normalizan
  proporcionalmente para que sumen 1.
* Consenso: promedio de las probabilidades sin margen de las casas disponibles.
* Movimiento: apertura → actual, cruces de números clave del spread (3, 7, 10)
  y del total, y movimientos simultáneos de varias casas.
* Límites declarados: sin datos de porcentaje de apuestas/dinero no se puede
  identificar "movimiento inverso" ni atribuir un movimiento a dinero
  profesional o a información privilegiada; sólo se describe el movimiento.

El modelo deportivo es independiente: nada de este módulo entra en sus variables.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import db

KEY_SPREADS = (3, 7, 10)
KEY_TOTALS = (37, 41, 44, 47, 51)
SPREAD_SD = 13.5  # desviación del margen para convertir spread en probabilidad si falta el moneyline


def implied(american: float | None) -> float | None:
    if american is None or (isinstance(american, float) and math.isnan(american)) or american == 0:
        return None
    a = float(american)
    return 100 / (a + 100) if a > 0 else -a / (-a + 100)


def no_vig(ml_home, ml_away) -> tuple[float | None, float | None]:
    """(prob. local, margen de la casa) sin margen, método proporcional."""
    ph, pa = implied(ml_home), implied(ml_away)
    if ph is None or pa is None:
        return None, None
    over = ph + pa
    return ph / over, over - 1


def spread_prob(spread_home_fav: float | None) -> float | None:
    """Prob. del local a partir del spread (positivo = local favorito por esos puntos)."""
    if spread_home_fav is None or (isinstance(spread_home_fav, float) and math.isnan(spread_home_fav)):
        return None
    return 0.5 * (1 + math.erf(spread_home_fav / (SPREAD_SD * math.sqrt(2))))


def crossed(a: float | None, b: float | None, keys) -> list[float]:
    if a is None or b is None or any(isinstance(v, float) and math.isnan(v) for v in (a, b)):
        return []
    lo, hi = sorted((abs(a), abs(b))) if (a >= 0) == (b >= 0) else (0, max(abs(a), abs(b)))
    out = [k for k in keys if lo < k <= hi or lo <= k < hi]
    if (a >= 0) != (b >= 0):
        out.append(0)  # cambió el favorito
    return sorted(set(out))


class MarketData:
    def __init__(self) -> None:
        self.lines = db.read_table("market_lines")
        self.snaps = db.read_table("market_snapshots")
        self.by_game = self.lines.set_index("game_id") if len(self.lines) else pd.DataFrame()

    def historical_prob(self, game_id: str) -> float | None:
        """Consenso nflverse (de cierre para partidos jugados), sin margen."""
        if self.by_game.empty or game_id not in self.by_game.index:
            return None
        r = self.by_game.loc[game_id]
        p, _ = no_vig(r.get("home_moneyline"), r.get("away_moneyline"))
        return p if p is not None else spread_prob(r.get("spread_line"))

    def game(self, game_id: str) -> dict:
        """Resumen de mercado de un partido: consenso sin margen, apertura, movimiento e historial."""
        out: dict = {"game_id": game_id, "books": [], "history": [], "p_home": None, "sources": []}
        if not self.by_game.empty and game_id in self.by_game.index:
            r = self.by_game.loc[game_id]
            p, vig = no_vig(r.get("home_moneyline"), r.get("away_moneyline"))
            out["nflverse"] = {"spread_home": _f(r.get("spread_line")), "total": _f(r.get("total_line")),
                               "ml_home": _f(r.get("home_moneyline")), "ml_away": _f(r.get("away_moneyline")),
                               "p_home": p, "vig": vig}
            out["sources"].append("nflverse (consenso; de cierre si el partido ya se jugó)")
        s = self.snaps[self.snaps["game_id"] == game_id] if len(self.snaps) else pd.DataFrame()
        if len(s):
            s = s.sort_values("fetched_at")
            last = s.groupby("provider").tail(1)
            for b in last.itertuples(index=False):
                p, vig = no_vig(getattr(b, "ml_home", None), getattr(b, "ml_away", None))
                # ESPN publica el spread con signo negativo para el favorito local; se pasa a "local favorito > 0"
                sp = -_f(b.spread_home) if _f(b.spread_home) is not None else None
                osp = -_f(getattr(b, "open_spread_home", None)) if _f(getattr(b, "open_spread_home", None)) is not None else None
                po, _ = no_vig(getattr(b, "open_ml_home", None), getattr(b, "open_ml_away", None))
                out["books"].append({
                    "provider": b.provider, "source": b.source, "fetched_at": b.fetched_at,
                    "spread_home": sp, "total": _f(b.total), "ml_home": _f(getattr(b, "ml_home", None)),
                    "ml_away": _f(getattr(b, "ml_away", None)), "p_home": p, "vig": vig,
                    "open_spread_home": osp, "open_total": _f(getattr(b, "open_total", None)), "open_p_home": po,
                    "spread_keys_crossed": crossed(osp, sp, KEY_SPREADS),
                    "total_keys_crossed": crossed(_f(getattr(b, "open_total", None)), _f(b.total), KEY_TOTALS),
                })
            for b in s.itertuples(index=False):
                p, _ = no_vig(getattr(b, "ml_home", None), getattr(b, "ml_away", None))
                out["history"].append({"fetched_at": b.fetched_at, "provider": b.provider,
                                       "spread_home": -_f(b.spread_home) if _f(b.spread_home) is not None else None,
                                       "total": _f(b.total), "p_home": p})
            out["sources"].append("ESPN (apertura y línea actual por casa); historial = instantáneas guardadas por esta app")
        probs = [b["p_home"] for b in out["books"] if b["p_home"] is not None]
        if probs:
            out["p_home"] = float(np.mean(probs))
            out["p_home_source"] = "Consenso de casas en vivo (sin margen)"
        elif out.get("nflverse", {}).get("p_home") is not None:
            out["p_home"] = out["nflverse"]["p_home"]
            out["p_home_source"] = "Consenso nflverse (sin margen)"
        # Movimiento simultáneo: varias casas movieron el spread en la misma dirección.
        moves = [(b["spread_home"] or 0) - (b["open_spread_home"] or 0) for b in out["books"]
                 if b["spread_home"] is not None and b["open_spread_home"] is not None]
        out["movement"] = {
            "spread_change_home": float(np.mean(moves)) if moves else None,
            "books_moving_same_way": (sum(1 for m in moves if m > 0), sum(1 for m in moves if m < 0)),
            "n_books": len(out["books"]),
        }
        out["limits"] = ("Sin datos de porcentaje de apuestas o de dinero no se puede identificar movimiento inverso ni "
                         "atribuir un movimiento a dinero profesional o información privilegiada; sólo se describe.")
        return out


def _f(x):
    try:
        v = float(x)
        return None if math.isnan(v) else v
    except (TypeError, ValueError):
        return None
