"""Análisis completo de un jugador para un partido: probabilidades, umbrales, factores y riesgos.

Ninguna probabilidad se ajusta con penalizaciones manuales. El impacto de cada factor se mide
re-simulando con números aleatorios comunes y el factor en su valor neutro; los escenarios
de riesgo (paliza, faltas, menos minutos) son probabilidades condicionadas dentro de la misma simulación.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..config import settings
from .calibration import Calibrator
from .features import BASE_STATS
from .models import EngineModels, feature_label
from .simulate import ALL_STATS, LADDERS, STAT_LABELS, STAT_SHORT, Prepared, SimResult, neutral_multipliers, simulate

FACTOR_GROUPS = {
    "pace": (["f_pace"], "Ritmo de juego esperado"),
    "defense": (["f_opp", "f_opp2", "f_defpos", "f_zone", "f_action"], "Emparejamiento con la defensa rival"),
    "venue": (["f_home", "f_split"], "Local / visitante"),
    "fatigue": (["f_b2b", "f_rest", "f_travel", "f_tz", "f_alt"], "Descanso, viajes y altitud"),
    "form": (["f_form"], "Forma reciente"),
    "teammates": (["f_vac", "f_ret", "f_vacfga"], "Bajas y regresos de compañeros"),
    "return": (["f_back"], "Regreso tras ausencia"),
}

TIERS = [
    (0.95, "Excepcional"),
    (0.90, "Muy alta"),
    (0.80, "Alta"),
    (0.70, "Moderada-alta"),
    (0.60, "Moderada"),
]

TRIVIAL_FRACTION = 0.6  # un umbral por debajo del 60 % de la proyección se considera trivial y no se publica


def tier(p: float) -> str:
    for lim, name in TIERS:
        if p >= lim:
            return name
    return "Descartada"


def stat_value(df: pd.DataFrame, stat: str) -> pd.Series:
    if stat in BASE_STATS:
        return df[stat]
    if stat == "reb":
        return df["oreb"] + df["dreb"]
    if stat == "pra":
        return df["pts"] + df["oreb"] + df["dreb"] + df["ast"]
    if stat == "pr":
        return df["pts"] + df["oreb"] + df["dreb"]
    if stat == "pa":
        return df["pts"] + df["ast"]
    if stat == "ra":
        return df["oreb"] + df["dreb"] + df["ast"]
    reb = df["oreb"] + df["dreb"]
    tens = (df["pts"] >= 10).astype(int) + (reb >= 10) + (df["ast"] >= 10) + (df["stl"] >= 10) + (df["blk"] >= 10)
    return (tens >= (2 if stat == "dd" else 3)).astype(int)


@dataclass
class PlayerContext:
    player_id: str
    name: str
    team_id: str
    opp_id: str
    home: bool
    position: str | None
    history: pd.DataFrame  # partidos jugados reales (orden cronológico)
    season: int
    uncertain_teammates: list[str] = field(default_factory=list)
    absent_teammates: list[str] = field(default_factory=list)
    injury_fetched_at: str | None = None
    injury_age_hours: float | None = None


def history_summary(h: pd.DataFrame, stat: str, season: int) -> dict:
    v = stat_value(h, stat).astype(float)
    cur = h["season"] == season
    vs = v[cur.values]
    out = {}
    for n in (3, 5, 10, 15, 20):
        out[f"l{n}"] = round(float(v.tail(n).mean()), 2) if len(v) else None
    out["season_avg"] = round(float(vs.mean()), 2) if len(vs) else None
    out["season_games"] = int(len(vs))
    out["median_l20"] = round(float(v.tail(20).median()), 2) if len(v) else None
    out["sd_l20"] = round(float(v.tail(20).std(ddof=1)), 2) if len(v) > 2 else None
    l15 = v.tail(15)
    out["cv_l15"] = round(float(l15.std(ddof=1) / l15.mean()), 3) if len(l15) > 2 and l15.mean() > 0 else None
    # tendencia: pendiente por partido de los últimos 10 (regresión lineal simple)
    t = v.tail(10).to_numpy()
    out["trend_l10"] = round(float(np.polyfit(np.arange(len(t)), t, 1)[0]), 3) if len(t) >= 5 else None
    home = h["home"].astype(bool).values
    out["home_avg"] = round(float(vs[home[cur.values]].mean()), 2) if (home[cur.values]).sum() else None
    out["away_avg"] = round(float(vs[~home[cur.values]].mean()), 2) if (~home[cur.values]).sum() else None
    out["last10"] = [int(x) for x in v.tail(10).tolist()]
    return out


def hit_counts(h: pd.DataFrame, stat: str, k: float, season: int) -> dict:
    v = stat_value(h, stat).astype(float)
    out = {}
    for n in (5, 10, 20):
        t = v.tail(n)
        out[f"l{n}"] = f"{int((t >= k).sum())}/{len(t)}"
    vs = v[(h["season"] == season).values]
    out["season"] = f"{int((vs >= k).sum())}/{len(vs)}"
    out["season_rate"] = round(float((vs >= k).mean()), 3) if len(vs) else None
    l15 = v.tail(15)
    out["l15_rate"] = round(float((l15 >= k).mean()), 3) if len(l15) else None
    return out


def data_quality(ctx: PlayerContext, row: pd.Series) -> dict:
    season_games = int((ctx.history["season"] == ctx.season).sum())
    comp = {}
    comp["muestra_temporada"] = round(35 * min(season_games / 20, 1.0), 1)
    comp["perfil_tiro"] = round(15 * min(float(row.get("shot_sample", 0) or 0) / 150, 1.0), 1)
    age = ctx.injury_age_hours
    comp["reporte_lesiones"] = round(20 * (1.0 if age is not None and age <= 6 else 0.5 if age is not None and age <= 24 else 0.0), 1)
    mins = ctx.history["minutes"].tail(10)
    sd = float(mins.std(ddof=1)) if len(mins) > 2 else 10.0
    comp["estabilidad_minutos"] = round(15 * max(0.0, 1 - sd / 10), 1)
    prev_games = int((ctx.history["season"] < ctx.season).sum())
    comp["historial_previo"] = round(15 * min(prev_games / 40, 1.0), 1)
    score = round(sum(comp.values()), 1)
    label = "Alta" if score >= 80 else "Media" if score >= 60 else "Baja"
    return {"score": score, "label": label, "components": comp, "season_games": season_games, "prev_season_games": prev_games}


def _cond(x: np.ndarray, mask: np.ndarray, k: float) -> float | None:
    if mask.sum() < 200:
        return None
    return float(np.mean(x[mask] >= k))


def analyze_player(
    E: EngineModels,
    cal: Calibrator,
    P_in: Prepared,
    i_in: int,
    ctx: PlayerContext,
    P_out: Prepared | None = None,
    i_out: int | None = None,
    n_sims: int | None = None,
    seed: int = 0,
) -> dict:
    """Devuelve {'props': [...], 'discarded': [...], 'player': {...}}."""
    n = n_sims or settings.n_sims
    n_f = min(n, 20000)
    row = P_in.rows.iloc[i_in]
    base = simulate(E, P_in, i_in, n, seed)
    alt = simulate(E, P_out, i_out, n, seed) if P_out is not None else None
    neutral_all = simulate(E, P_in, i_in, n_f, seed + 1, mult_override={st: 1.0 for st in BASE_STATS})
    base_f = simulate(E, P_in, i_in, n_f, seed + 1)
    factor_sims: dict[str, SimResult] = {}
    for g, (feats, _) in FACTOR_GROUPS.items():
        mo = neutral_multipliers(E, P_in, i_in, feats)
        if all(abs(mo[st] - base_f.mults[st]) < 1e-9 for st in BASE_STATS):
            continue
        factor_sims[g] = simulate(E, P_in, i_in, n_f, seed + 1, mult_override=mo)

    dq = data_quality(ctx, row)
    player_info = {
        "player_id": ctx.player_id, "name": ctx.name, "team_id": ctx.team_id, "opp_id": ctx.opp_id, "home": ctx.home,
        "position": ctx.position, "projected_minutes": round(base.proj_minutes, 1),
        "minutes_p10_p90": [round(float(np.percentile(base.minutes, 10)), 1), round(float(np.percentile(base.minutes, 90)), 1)],
        "expected_margin": round(base.mu_margin, 1), "data_quality": dq,
        "minutes_history": {
            "l5": round(float(ctx.history["minutes"].tail(5).mean()), 1),
            "l10": round(float(ctx.history["minutes"].tail(10).mean()), 1),
            "season": round(float(ctx.history.loc[ctx.history["season"] == ctx.season, "minutes"].mean()), 1)
            if (ctx.history["season"] == ctx.season).any() else None,
            "starter_share_recent": round(float(row.get("starter_ew", 0) or 0), 2),
        },
        "usage_proxy": _usage_proxy(ctx.history),
        "shot_profile": {k.replace("share_", ""): round(float(row.get(k) or 0), 3) for k in row.index if str(k).startswith("share_")},
        "assisted_share": round(float(row.get("assisted_share") or 0), 3) if pd.notna(row.get("assisted_share")) else None,
        "rates_per36": {st: round(base.rates[st] * 36, 2) for st in BASE_STATS},
        "context_multipliers": {st: round(base.mults[st], 3) for st in BASE_STATS},
        "uncertain_teammates": ctx.uncertain_teammates,
        "absent_teammates": ctx.absent_teammates,
    }

    props, discarded = [], []
    flags_common = _common_flags(ctx, row, base)
    for st in ALL_STATS:
        x = base.samples[st]
        mean = float(x.mean())
        if mean <= 0:
            continue
        hs = history_summary(ctx.history, st, ctx.season)
        ladder = LADDERS[st]
        p_raw = {k: float(np.mean(x >= k)) for k in ladder}
        p_alt = {k: float(np.mean(alt.samples[st] >= k)) for k in ladder} if alt else None
        p_cal = {k: float(cal(st, p_raw[k])) for k in ladder}
        p_cal_alt = {k: float(cal(st, p_alt[k])) for k in ladder} if p_alt else None
        p_final = {k: min(p_cal[k], p_cal_alt[k]) if p_cal_alt else p_cal[k] for k in ladder}
        p_neutral = {k: float(cal(st, float(np.mean(neutral_all.samples[st] >= k)))) for k in ladder}

        def nontrivial(k):
            return st in ("dd", "td") or k >= TRIVIAL_FRACTION * mean

        chosen = []
        ok = [k for k in ladder if p_final[k] >= settings.min_probability and nontrivial(k)]
        if ok:
            chosen.append(max(ok))
            strong = [k for k in ok if p_final[k] >= 0.85 and k < chosen[0]]
            if strong:
                chosen.append(max(strong))
        # Descartes tras el análisis contextual: superaba el 60 % sin contexto y cae por debajo con contexto
        base_ok = [k for k in ladder if p_neutral[k] >= settings.min_probability and nontrivial(k)]
        if base_ok:
            kb = max(base_ok)
            if p_final[kb] < settings.min_probability and kb not in chosen:
                neg = _factor_deltas(st, kb, base_f, factor_sims, cal)
                worst = [f for f in sorted(neg, key=lambda f: f["delta_pp"]) if f["delta_pp"] < 0][:3]
                discarded.append({
                    "stat": st, "threshold": kb, "probability": round(p_final[kb], 4),
                    "probability_without_context": round(p_neutral[kb], 4),
                    "reason": f"Superaba el 60 % sin contexto ({p_neutral[kb] * 100:.1f} %) pero queda en "
                    f"{p_final[kb] * 100:.1f} % tras el análisis contextual"
                    + (f" y de disponibilidad de compañeros" if p_cal_alt else "")
                    + (". Factores que más restan: " + "; ".join(f"{f['label']} ({f['delta_pp']:+.1f} pp)" for f in worst)
                       if worst else "."),
                })
        for k in chosen:
            p = min(p_final[k], settings.max_probability)
            fac = _factor_deltas(st, k, base_f, factor_sims, cal)
            scen = _scenarios(base, st, k, p_raw[k])
            risks = [
                {"label": f["label"], "detail": f["detail"], "impact_pp": f["delta_pp"], "kind": "contexto"}
                for f in fac if f["delta_pp"] <= -1.0
            ] + [s for s in scen if s["impact_pp"] <= -1.0]
            if p_cal_alt is not None:
                risks.append({
                    "label": "Compañeros en duda",
                    "detail": f"Si juegan: {p_cal[k] * 100:.1f} %; si no juegan: {p_cal_alt[k] * 100:.1f} %. "
                    "Se publica el escenario menos favorable hasta que se confirme su estado.",
                    "impact_pp": round((min(p_cal[k], p_cal_alt[k]) - max(p_cal[k], p_cal_alt[k])) * 100, 1),
                    "kind": "disponibilidad",
                })
            risks += _stat_flags(st, ctx, row, hs, base)
            risks += flags_common
            favorable = [
                {"label": f["label"], "detail": f["detail"], "impact_pp": f["delta_pp"]} for f in fac if f["delta_pp"] >= 1.0
            ]
            favorable += _favorable_flags(st, k, ctx, hs, base)
            risk_pp = sum(-r["impact_pp"] for r in risks if r.get("kind") in ("escenario", "contexto", "disponibilidad") and r["impact_pp"] < 0)
            risk_level = "Bajo" if risk_pp < 6 else "Medio" if risk_pp < 15 else "Alto"
            hc = hit_counts(ctx.history, st, k, ctx.season)
            q = np.percentile(x, [10, 25, 50, 75, 90])
            props.append({
                "stat": st, "stat_label": STAT_LABELS[st], "threshold": k,
                "label": (f"{STAT_LABELS[st]}" if st in ("dd", "td") else f"{int(k)}+ {STAT_SHORT[st]}"),
                "probability": round(p, 4), "probability_raw": round(p_raw[k], 4),
                "probability_calibrated": round(p_cal[k], 4), "calibrated": cal.has(st),
                "probability_without_context": round(p_neutral[k], 4),
                "probability_if_uncertain_out": round(p_cal_alt[k], 4) if p_cal_alt else None,
                "tier": tier(p), "projection": round(mean, 2), "median": float(q[2]),
                "percentiles": {"p10": float(q[0]), "p25": float(q[1]), "p75": float(q[3]), "p90": float(q[4])},
                "distribution": _distribution(x, st),
                "ladder": [{"threshold": kk, "probability": round(min(p_final[kk], settings.max_probability), 4)} for kk in ladder],
                "history": hs, "hits": hc,
                "consistency": round(1 - min(hs["cv_l15"], 1.0), 3) if hs.get("cv_l15") is not None else 0.0,
                "favorable": favorable, "risks": risks, "risk_level": risk_level, "risk_pp": round(risk_pp, 1),
            })
    return {"player": player_info, "props": props, "discarded": discarded}


def _usage_proxy(h: pd.DataFrame) -> dict:
    t = h.tail(10)
    mins = max(float(t["minutes"].sum()), 1.0)
    return {
        "fga_per36": round(float(t["fga"].sum()) / mins * 36, 1),
        "fta_per36": round(float(t["fta"].sum()) / mins * 36, 1),
        "tov_per36": round(float(t["tov"].sum()) / mins * 36, 1),
        "tpa_per36": round(float(t["tpa"].sum()) / mins * 36, 1),
        "note": "Uso aproximado a partir del boxscore (tiros, tiros libres y pérdidas por 36 min). "
        "Toques, tiempo de posesión, asistencias potenciales y oportunidades de rebote requieren datos de tracking "
        "de NBA.com, no disponibles en esta instalación.",
    }


def _distribution(x: np.ndarray, st: str) -> list[dict]:
    hi = int(np.percentile(x, 99.5)) + 1
    counts = np.bincount(np.clip(x, 0, hi).astype(int), minlength=hi + 1)
    return [{"value": int(v), "p": round(float(c) / len(x), 4)} for v, c in enumerate(counts) if c > 0]


def _factor_deltas(st: str, k: float, base_f: SimResult, factor_sims: dict[str, SimResult], cal: Calibrator) -> list[dict]:
    p0 = float(cal(st, float(np.mean(base_f.samples[st] >= k))))
    out = []
    for g, sim in factor_sims.items():
        pn = float(cal(st, float(np.mean(sim.samples[st] >= k))))
        d = (p0 - pn) * 100
        feats, label = FACTOR_GROUPS[g]
        out.append({"group": g, "label": label, "delta_pp": round(d, 1), "detail": _factor_detail(g, base_f, sim)})
    return out


def _factor_detail(g: str, base: SimResult, neutral: SimResult) -> str:
    parts = []
    for st in ("pts", "ast", "dreb", "tpm"):
        r = base.mults[st] / max(neutral.mults[st], 1e-9)
        if abs(r - 1) >= 0.02:
            parts.append(f"{STAT_SHORT[st]} {(r - 1) * 100:+.0f} %")
    return ("Efecto estimado sobre la tasa esperada: " + ", ".join(parts)) if parts else "Efecto pequeño sobre la tasa esperada"


def _scenarios(sim: SimResult, st: str, k: float, p: float) -> list[dict]:
    x = sim.samples[st]
    out = []
    blow = np.abs(sim.margin) >= 20
    pc = _cond(x, blow, k)
    if pc is not None:
        out.append({
            "label": "Partido desequilibrado (diferencia ≥ 20)",
            "detail": f"Probabilidad del escenario {blow.mean() * 100:.0f} %; en ese caso el acierto baja a {pc * 100:.0f} %.",
            "impact_pp": round(blow.mean() * (pc - p) * 100, 1), "scenario_prob": round(float(blow.mean()), 3),
            "conditional_probability": round(pc, 3), "kind": "escenario",
        })
    low = sim.minutes <= sim.proj_minutes - 6
    pc = _cond(x, low, k)
    if pc is not None:
        out.append({
            "label": "Reducción de minutos (6 o más por debajo de lo previsto)",
            "detail": f"Probabilidad {low.mean() * 100:.0f} %; en ese caso el acierto es {pc * 100:.0f} %.",
            "impact_pp": round(low.mean() * (pc - p) * 100, 1), "scenario_prob": round(float(low.mean()), 3),
            "conditional_probability": round(pc, 3), "kind": "escenario",
        })
    pc = _cond(x, sim.foul_flag, k)
    if pc is not None:
        out.append({
            "label": "Problemas de faltas (5 o más)",
            "detail": f"Frecuencia histórica en su tramo de minutos {sim.foul_flag.mean() * 100:.0f} %; en ese caso el acierto es {pc * 100:.0f} %.",
            "impact_pp": round(sim.foul_flag.mean() * (pc - p) * 100, 1), "scenario_prob": round(float(sim.foul_flag.mean()), 3),
            "conditional_probability": round(pc, 3), "kind": "escenario",
        })
    return out


def _common_flags(ctx: PlayerContext, row: pd.Series, sim: SimResult) -> list[dict]:
    out = []
    ms = float(row.get("miss_streak") or 0)
    if ms >= 3:
        out.append({"label": "Regreso de lesión o ausencia",
                    "detail": f"Viene de {int(ms)} partidos sin jugar; minutos proyectados {sim.proj_minutes:.1f} "
                    f"(media de sus últimos 10 jugados: {ctx.history['minutes'].tail(10).mean():.1f}). Posible restricción de minutos.",
                    "impact_pp": 0.0, "kind": "aviso"})
    se = float(row.get("starter_ew") or 0)
    if 0.2 < se < 0.8:
        out.append({"label": "Rol cambiante", "detail": f"Titular en aprox. {se * 100:.0f} % de sus partidos recientes.",
                    "impact_pp": 0.0, "kind": "aviso"})
    sg = int((ctx.history["season"] == ctx.season).sum())
    if sg < 15:
        out.append({"label": "Muestra reducida", "detail": f"Solo {sg} partidos esta temporada; el modelo se apoya más en la temporada anterior y en la media de su posición.",
                    "impact_pp": 0.0, "kind": "aviso"})
    if float(row.get("b2b") or 0) > 0:
        out.append({"label": "Back-to-back", "detail": "Juega en días consecutivos; su efecto ya está incluido en el factor de descanso.",
                    "impact_pp": 0.0, "kind": "aviso"})
    return out


def _stat_flags(st: str, ctx: PlayerContext, row: pd.Series, hs: dict, sim: SimResult) -> list[dict]:
    out = []
    h = ctx.history
    if hs.get("cv_l15") is not None and hs["cv_l15"] > 0.5 and st not in ("dd", "td", "stl", "blk", "oreb"):
        out.append({"label": "Inconsistencia reciente", "detail": f"Coeficiente de variación en los últimos 15: {hs['cv_l15']:.2f}.",
                    "impact_pp": 0.0, "kind": "aviso"})
    if st in ("pts", "pr", "pa", "pra"):
        t5, ts = h.tail(5), h[h["season"] == ctx.season]
        if t5["fga"].sum() >= 20 and ts["fga"].sum() >= 60:
            f5 = t5["fgm"].sum() / t5["fga"].sum()
            fs = ts["fgm"].sum() / ts["fga"].sum()
            if f5 - fs <= -0.05:
                out.append({"label": "Baja efectividad de tiro reciente",
                            "detail": f"TC% últimos 5: {f5 * 100:.1f} % frente a {fs * 100:.1f} % en la temporada.",
                            "impact_pp": 0.0, "kind": "aviso"})
            elif f5 - fs >= 0.07:
                out.append({"label": "Acierto reciente por encima de su nivel",
                            "detail": f"TC% últimos 5: {f5 * 100:.1f} % frente a {fs * 100:.1f} %; es probable cierta regresión (ya considerada en el modelo).",
                            "impact_pp": 0.0, "kind": "aviso"})
        a = row.get("assisted_share")
        if a is not None and pd.notna(a) and a >= 0.75:
            out.append({"label": "Dependencia del pase de compañeros",
                        "detail": f"{a * 100:.0f} % de sus canastas recientes fueron asistidas.", "impact_pp": 0.0, "kind": "aviso"})
    if st == "tpm":
        t5, ts = h.tail(5), h[h["season"] == ctx.season]
        if t5["tpa"].sum() >= 10 and ts["tpa"].sum() >= 30:
            f5 = t5["tpm"].sum() / t5["tpa"].sum()
            fs = ts["tpm"].sum() / ts["tpa"].sum()
            if f5 - fs <= -0.06:
                out.append({"label": "Mala racha en triples", "detail": f"3P% últimos 5: {f5 * 100:.1f} % frente a {fs * 100:.1f} %.",
                            "impact_pp": 0.0, "kind": "aviso"})
    if st in BASE_STATS:
        base_rate = sim.rates[st]
        l5m = float(row.get("L5_minutes") or 0)
        if l5m > 0 and base_rate > 0:
            r5 = float(row.get(f"L5_{st}") or 0) / l5m
            if r5 > 1.3 * base_rate and st not in ("stl", "blk", "oreb"):
                out.append({"label": "Rendimiento reciente elevado",
                            "detail": f"Su ritmo por minuto en los últimos 5 supera en {(r5 / base_rate - 1) * 100:.0f} % su tasa base; "
                            "el modelo solo retiene la parte de las rachas que históricamente se mantiene.",
                            "impact_pp": 0.0, "kind": "aviso"})
    return out


def _favorable_flags(st: str, k: float, ctx: PlayerContext, hs: dict, sim: SimResult) -> list[dict]:
    out = []
    mins = ctx.history["minutes"].tail(10)
    if len(mins) >= 5 and mins.std(ddof=1) <= 3.5:
        out.append({"label": "Minutos estables", "detail": f"Desviación de {mins.std(ddof=1):.1f} min en sus últimos 10 partidos.", "impact_pp": 0.0})
    if hs.get("l10") is not None and hs["l10"] >= k * 1.15 and st not in ("dd", "td"):
        out.append({"label": "Margen sobre el umbral", "detail": f"Promedia {hs['l10']} en los últimos 10 frente a un umbral de {k:g}.", "impact_pp": 0.0})
    return out
