"""Agente crítico: intenta invalidar cada pronóstico antes de mostrarlo.

Es un análisis independiente y cuantitativo: reúne la evidencia a favor y en
contra de cada equipo, las contradicciones entre modelos y con el mercado, la
información faltante y las condiciones que cambiarían el ganador proyectado.
NUNCA modifica probabilidades: sólo las explica y las pone a prueba.
"""
from __future__ import annotations

MARKET_GAP = 0.08          # diferencia deportivo vs mercado que se considera contradicción
SIGNIFICANT_FACTOR = 0.5   # puntos de aporte para listar un factor


def critique(ctx: dict) -> dict:
    home, away = ctx["home"], ctx["away"]
    p_sport, p_market, p_final = ctx["p_sport"], ctx.get("p_market"), ctx["p_final"]
    fav = home if p_final >= 0.5 else away
    dog = away if fav == home else home
    margin = ctx["margin_home"] if fav == home else -ctx["margin_home"]
    pro = {home: [], away: []}

    # 1) Aportes del modelo de puntos: lo que empuja a cada equipo.
    for team, contribs in ((home, ctx.get("contrib_home", [])), (away, ctx.get("contrib_away", []))):
        for c in contribs:
            if c["points"] >= SIGNIFICANT_FACTOR:
                pro[team].append(f"{c['label']}: {c['points']:+.1f} pts en su proyección")
    # 2) Ventajas tácticas con magnitud significativa.
    for m in ctx.get("matchups", []):
        if m.get("advantage") in pro and m.get("significant"):
            pro[m["advantage"]].append(f"{m['title']}: {m['summary']} (magnitud {m['edge']:+.2f} DE)")
    # 3) Bajas.
    for team, inj in ((home, ctx.get("inj_home")), (away, ctx.get("inj_away"))):
        other = away if team == home else home
        if inj and inj.get("v2_points_off", 0) <= -0.5:
            pro[other].append(f"Bajas de {team} le restan {inj['v2_points_off']:.1f} pts a su ofensiva")
        if inj and inj.get("v2_points_def", 0) >= 0.5:
            pro[other].append(f"Bajas defensivas de {team}: el rival suma {inj['v2_points_def']:+.1f} pts")

    contradictions, missing, flips = [], [], []
    if p_market is not None and abs(p_sport - p_market) >= MARKET_GAP:
        side = home if p_market > p_sport else away
        contradictions.append(
            f"El mercado sin margen da a {home} {p_market:.0%} y el modelo deportivo {p_sport:.0%}: "
            f"el mercado es más optimista con {side} ({abs(p_market - p_sport) * 100:.0f} pp de diferencia). "
            "En la validación histórica el mercado de cierre fue más preciso que el modelo deportivo.")
    if p_market is not None and (p_market >= 0.5) != (p_sport >= 0.5):
        contradictions.append(f"El modelo deportivo y el mercado eligen ganadores distintos.")
    for name, p in (ctx.get("model_votes") or {}).items():
        if p is not None and (p >= 0.5) != (p_final >= 0.5):
            contradictions.append(f"{name} favorece a {dog} ({max(p, 1 - p):.0%}).")
    if pro[dog]:
        contradictions.append(f"{dog} tiene {len(pro[dog])} factores a favor pese a no ser favorito.")
    mv = ctx.get("movement") or {}
    if mv.get("spread_change_home") not in (None, 0):
        toward = home if mv["spread_change_home"] > 0 else away
        if toward == dog:
            contradictions.append(f"La línea se movió hacia {dog} desde la apertura ({abs(mv['spread_change_home']):.1f} pts).")

    if not ctx.get("weather_known", True):
        missing.append("Pronóstico del clima no disponible para un partido al aire libre.")
    if not ctx.get("official_report", True):
        missing.append("Sin designaciones finales del reporte oficial de lesiones.")
    if ctx.get("min_games", 99) < 4:
        missing.append(f"Muestra pequeña: {ctx['min_games']} partidos en la temporada.")
    if p_market is None:
        missing.append("Sin línea de mercado disponible para este partido.")
    if ctx.get("new_qb"):
        missing.append(f"QB con poca o ninguna muestra en la NFL: {', '.join(ctx['new_qb'])}. Su nivel se asume de suplente promedio.")

    # 4) Condiciones que cambiarían el ganador: escenarios con impacto mayor que el margen.
    for sc in ctx.get("scenarios", []):
        swing = sc["delta_margin_home"] if fav == home else -sc["delta_margin_home"]
        if margin + swing <= 0:
            flips.append(f"{sc['label']}: el margen pasaría de {margin:+.1f} a {margin + swing:+.1f} → ganaría {dog}.")
        elif abs(swing) >= 1.0:
            flips.append(f"{sc['label']}: el margen cambiaría {swing:+.1f} pts (sigue {fav}).")
    flips.append(f"Una diferencia de {abs(margin):.1f} pts equivale a menos de una posesión: "
                 f"una pérdida de balón en campo propio vale ~4 pts.") if abs(margin) < 3.5 else None
    flips = [f for f in flips if f]

    weight = len(contradictions) + len(missing)
    fav_p = max(p_final, 1 - p_final)
    if fav_p < 0.55 or (weight >= 3 and fav_p < 0.65):
        verdict = "Incierto: la evidencia no permite separar a los equipos con confianza."
    elif weight >= 2:
        verdict = "Pronóstico con reservas: hay evidencia relevante en contra."
    else:
        verdict = "La evidencia disponible es consistente con el favorito."
    return {"for": pro, "favorite": fav, "underdog": dog, "contradictions": contradictions,
            "missing": missing, "flip_conditions": flips, "verdict": verdict,
            "note": "El agente crítico no cambia probabilidades: sólo señala evidencia cuantitativa a favor y en contra."}
