"""Efecto de la lluvia en los puntos, medido con datos históricos.

Historia: nflverse publica en el play-by-play la descripción del clima de cada partido
(p. ej. "Rain Temp: 53° F, Humidity: 87%, Wind: NE 4 mph"). De ahí se marca si hubo
lluvia o nieve en partidos al aire libre.

Medición: residuo del total de puntos (real − proyectado por el modelo deportivo v2 en el
backtest estricto) en partidos con lluvia. El coeficiente se estima en las temporadas de
validación y se comprueba en las de prueba; el de producción usa todas las temporadas.

Uso en vivo: ajuste esperado = coeficiente × probabilidad de lluvia del pronóstico,
repartido a partes iguales entre ambos equipos. La lluvia no comprimió el margen en la
historia (un ajuste proporcional empeoró la probabilidad de victoria), así que el ajuste
mueve el total y casi no cambia quién gana. La nieve no mostró efecto medible (pocos
partidos) y no se ajusta.
"""
from __future__ import annotations

import math
import re

import numpy as np
import pandas as pd

from . import db

RAIN_RE = re.compile(r"rain|shower|drizzle|storm|thunder|sleet")
NO_RAIN_RE = re.compile(r"no rain|chance of rain|rain later|rain expected|rain possible|% rain")
SNOW_RE = re.compile(r"snow|flurr|blizzard")
NO_SNOW_RE = re.compile(r"no snow|chance of snow")
SNOW_TEMP_F = 33.0  # a esta temperatura o menos la precipitación se trata como nieve


def parse(text) -> tuple[bool, bool]:
    """(lluvia, nieve) a partir de la descripción del clima del partido."""
    t = str(text or "").lower()
    rain = bool(RAIN_RE.search(t)) and not NO_RAIN_RE.search(t)
    snow = bool(SNOW_RE.search(t)) and not NO_SNOW_RE.search(t)
    return rain, snow


def game_weather_from_pbp(pbp: pd.DataFrame, season: int) -> pd.DataFrame:
    if "weather" not in pbp.columns:
        return pd.DataFrame(columns=["game_id", "season", "weather", "rain", "snow"])
    g = pbp[["game_id", "weather"]].drop_duplicates("game_id").copy()
    flags = g["weather"].map(parse)
    g["rain"] = [int(f[0]) for f in flags]
    g["snow"] = [int(f[1]) for f in flags]
    g["season"] = season
    return g[["game_id", "season", "weather", "rain", "snow"]]


def backfill(seasons: list[int]) -> int:
    """Llena game_weather leyendo sólo la columna de clima del play-by-play guardado."""
    from .sources import nflverse
    frames = []
    for s in seasons:
        try:
            nflverse.pbp(s, None)  # descarga si falta
            path = nflverse.RAW_DIR / f"pbp_{s}.csv.gz"
            df = pd.read_csv(path, usecols=["game_id", "weather"], low_memory=False)
            frames.append(game_weather_from_pbp(df, s))
        except Exception:  # una temporada sin archivo no bloquea el resto
            continue
    if not frames:
        return 0
    out = pd.concat(frames, ignore_index=True)
    db.write_df(out, "game_weather")
    return len(out)


# ------------------------------------------------------------------ estimación
def _paired(e1: np.ndarray, e0: np.ndarray) -> dict:
    d = e1 - e0
    se = d.std(ddof=1) / math.sqrt(len(d)) if len(d) > 1 else float("nan")
    return {"delta": float(d.mean()), "z": float(d.mean() / se) if se and se > 0 else 0.0}


def estimate(val_seasons=(2019, 2020, 2021)) -> dict | None:
    if not (db.table_exists("backtest_v2_games") and db.table_exists("game_weather")):
        return None
    G = db.read_table("backtest_v2_games").drop_duplicates("game_id")
    W = db.read_table("game_weather")[["game_id", "rain", "snow"]]
    roof = db.read_df("SELECT game_id, roof FROM schedule")
    G = G.merge(W, on="game_id").merge(roof, on="game_id")
    G = G[G["roof"].isin(["outdoors", "open"])].copy()
    G["pred_tot"] = G["pred_a_ridge_inj"] + G["pred_b_ridge_inj"]
    G["real_tot"] = G["pts_a"] + G["pts_b"]
    G["res"] = G["real_tot"] - G["pred_tot"]
    val = G[G["season"].isin(val_seasons)]
    test = G[G["season"] > max(val_seasons)]
    rv, rt = val[val["rain"] == 1], test[test["rain"] == 1]
    if len(rv) < 10 or len(rt) < 10:
        return None
    coef_val = float(rv["res"].mean())
    e0 = (rt["pred_tot"] - rt["real_tot"]).abs().to_numpy()
    e1 = (rt["pred_tot"] + coef_val - rt["real_tot"]).abs().to_numpy()
    rain_all = G[G["rain"] == 1]["res"]
    snow_all = G[G["snow"] == 1]["res"]
    dry = G[(G["rain"] == 0) & (G["snow"] == 0)]["res"]
    out = {
        "coef_total": float(rain_all.mean()),
        "coef_se": float(rain_all.std(ddof=1) / math.sqrt(len(rain_all))),
        "n_rain": int(len(rain_all)),
        "coef_validation": coef_val, "n_validation": int(len(rv)),
        "test": {"games": int(len(rt)), "mae_total_base": float(e0.mean()), "mae_total_adj": float(e1.mean()),
                 "realized_effect": float(rt["res"].mean()), **_paired(e1, e0)},
        "snow": {"n": int(len(snow_all)), "mean_res": float(snow_all.mean()) if len(snow_all) else None,
                 "se": float(snow_all.std(ddof=1) / math.sqrt(len(snow_all))) if len(snow_all) > 1 else None},
        "dry_mean_res": float(dry.mean()),
        "seasons": [int(G["season"].min()), int(G["season"].max())],
        "adopted": bool(e1.mean() < e0.mean() and _paired(e1, e0)["z"] <= -1.96),
        "note": ("La evaluación usa la lluvia observada (como si el pronóstico fuera perfecto); en vivo el ajuste se "
                 "multiplica por la probabilidad de lluvia del pronóstico, así que la ganancia real es menor cuando hay duda."),
    }
    db.kv_set("weather_effect", out)
    return out


def effect() -> dict | None:
    return db.kv_get("weather_effect")


def rain_probability(wx: dict) -> float | None:
    """Probabilidad de lluvia durante el partido según el pronóstico, o None si no aplica."""
    if not wx or not wx.get("outdoor"):
        return None
    p = wx.get("precip_prob")
    if p is None or (isinstance(p, float) and math.isnan(p)):
        return None
    temp = wx.get("temp")
    if temp is not None and temp <= SNOW_TEMP_F:
        return None  # sería nieve: sin efecto medible
    return float(min(max(p / 100.0, 0.0), 1.0))


def adjustment(wx: dict, played: bool) -> dict | None:
    """Ajuste de puntos por lluvia para un partido futuro (None si no aplica)."""
    if played:
        return None
    ef = effect()
    if not ef or not ef.get("adopted"):
        return None
    p = rain_probability(wx)
    if p is None:
        snow = wx and wx.get("outdoor") and wx.get("precip_prob") and wx.get("temp") is not None \
            and wx["temp"] <= SNOW_TEMP_F
        if snow:
            return {"p_rain": 0.0, "points_each": 0.0, "total": 0.0, "snow": True, "precip_prob": wx.get("precip_prob"),
                    "text": f"Posible nieve ({wx['precip_prob']:.0f}% de precipitación a {wx['temp']:.0f}°F): "
                            "sin ajuste, la nieve no mostró efecto medible en los datos históricos."}
        return None
    total = ef["coef_total"] * p
    if abs(total) < 0.1:  # probabilidad de lluvia despreciable: sin ajuste que mostrar
        return None
    return {"p_rain": p, "points_each": total / 2, "total": total, "snow": False, "coef_total": ef["coef_total"],
            "coef_se": ef["coef_se"],
            "text": f"Lluvia {p:.0%} probable: total {total:+.1f} pts ({total / 2:+.1f} por equipo). "
                    f"Con lluvia, el total histórico quedó {ef['coef_total']:+.1f} ± {ef['coef_se']:.1f} pts "
                    f"bajo la proyección ({ef['n_rain']} partidos)."}
