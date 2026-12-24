"""Texto de metodología mostrado en la aplicación (fórmulas y supuestos)."""

METHODOLOGY = [
    {
        "title": "1. Datos y fuentes",
        "body": [
            "Calendario, marcadores, sede, techo, superficie, descanso y clima registrado: nflverse (schedules/games.csv).",
            "Estadísticas jugada por jugada (EPA, success rate, posesiones, zona roja, capturas, pérdidas): nflverse play-by-play (modelo EP de nflfastR).",
            "Blitz y número de pass rushers: charting abierto de FTN Data publicado por nflverse (desde 2022, licencia CC-BY-SA 4.0).",
            "Reporte oficial de lesiones de la NFL, snaps por jugador y rosters semanales: nflverse.",
            "Estado de lesiones actualizado entre reportes oficiales y depth chart de quarterbacks: endpoints públicos de ESPN (se etiquetan como no oficiales).",
            "Pronóstico del clima para partidos al aire libre: Open-Meteo, con respaldo del Servicio Meteorológico de EE.UU. (weather.gov) y de MET Norway (api.met.no, CC BY 4.0) para sedes fuera de EE.UU. Ninguno requiere API key.",
            "Las columnas de mercado (spread, total, moneyline) se eliminan del calendario que usa el modelo deportivo: el modelo deportivo NUNCA usa cuotas. Se guardan aparte (tabla market_lines) sólo para la versión informada por el mercado y la pestaña Inteligencia de Mercado.",
            "Líneas en vivo: ESPN (DraftKings: apertura y actual) y, opcionalmente, The Odds API con NFLPP_ODDS_API_KEY (varias casas). Cada actualización guarda una instantánea; el historial de movimiento son esas instantáneas, no se inventa lo que no se observó.",
            "Cada fuente guarda fecha y hora de su última actualización (pestaña Metodología y barra superior).",
        ],
    },
    {
        "title": "2. Ratings ajustados por rival",
        "body": [
            "Para cada métrica y (puntos, EPA/jugada, EPA por pase, EPA por carrera, success rate, posesiones, puntos por posesión, tasa de capturas, pérdidas, explosivas, TD en zona roja, terceros downs) se ajusta:",
            "y(ofensiva A, defensa B) = μ + off[A] + def[B] + h·localía + ε",
            "por mínimos cuadrados ponderados con penalización ridge λ·Σ(off² + def²). La penalización equivale a añadir λ partidos 'promedio' a cada equipo: con pocos partidos el rating se acerca al promedio de la liga (control de muestras pequeñas).",
            "Peso de cada partido: w = (jugadas/jugadas promedio) · 0.5^(antigüedad en semanas / vida media). Así los partidos recientes pesan más y la temporada anterior aporta información al inicio de la nueva.",
            "Al ajustar por rival, 30 puntos contra la mejor defensa valen más que 30 contra la peor.",
            "Se calcula además una versión de 'forma reciente' con vida media corta (3 semanas).",
        ],
    },
    {
        "title": "3. Proyección de puntos",
        "body": [
            "Los puntos del equipo A contra la defensa de B se estiman con una regresión ridge sobre variables estandarizadas:",
            "Puntos_A = β0 + β1·[μ + off_pts(A) + def_pts(B)] + β2·forma reciente + β3·EPA esperado + β4·(pts por posesión × posesiones esperadas) + β5·success rate + β6·capturas + β7·pérdidas + β8·explosivas + β9·zona roja + β10·localía + β11·descanso + β12·zona horaria + β13·distancia + β14·viento + β15·frío + β16·cambio de QB + β17·nivel del QB",
            "Cambio de QB = (nivel del QB titular esperado − nivel de los QBs que jugaron los partidos anteriores del equipo) × dropbacks por partido. Nivel = EPA por dropback de las últimas 3 temporadas, encogido hacia el nivel de reemplazo con 250 dropbacks a priori. Corrige los ratings cuando el titular falta, regresa de una lesión o cambia.",
            "EPA esperado = tasa de pase esperada × (EPA pase ofensiva A + EPA pase permitido por B) + (1 − tasa de pase) × (EPA carrera A + EPA carrera permitido por B): combina el estilo de A con las debilidades de B.",
            "Posesiones esperadas = promedio de las tendencias de ritmo de ambos equipos (ajustadas por rival).",
            "El mismo cálculo se hace para B contra la defensa de A.",
            "Los coeficientes β se estiman con temporadas anteriores (walk-forward). La localía NO se asume: su efecto es el coeficiente estimado con datos.",
        ],
    },
    {
        "title": "4. Lesiones",
        "body": [
            "Sólo se aplican en la proyección principal las bajas confirmadas: reporte oficial 'Out', listas de reserva (IR/PUP/NFI) o suspensiones.",
            "'Doubtful' y 'Questionable' no se tratan como bajas: se muestran como escenario ('si no juega…') y bajan la confianza si se trata del QB titular. El simulador permite incluirlos.",
            "QB: el titular esperado se toma del depth chart de ESPN (si no está disponible, de los dropbacks recientes) y de las bajas aplicadas. Su efecto entra por las variables 'cambio de QB' y 'nivel del QB', cuyos coeficientes se calibran en el backtest con el titular real de cada partido histórico. Añadirlas redujo el error de puntos y el Brier tanto en validación como en prueba.",
            "Otras posiciones: impacto = valor posicional a priori × % de snaps del jugador en los últimos 3 partidos del equipo (máx. 4 pts por unidad). Valores a priori (pts por partido para un titular a tiempo completo): WR 0.55, TE 0.40, RB 0.30, T 0.45, G 0.30, C 0.35, DE 0.45, DT 0.30, LB 0.25, CB 0.45, S 0.30.",
            "Estos valores a priori NO están calibrados con el backtest (no existen reportes históricos tal como se conocían antes de cada partido). Si un jugador ya faltó en partidos recientes, su % de snaps reciente es bajo y su impacto también: los ratings ya reflejan su ausencia.",
        ],
    },
    {
        "title": "5. Simulación Monte Carlo",
        "body": [
            "50,000 escenarios por partido (configurable, mínimo 10,000). Con 50,000 el error de Monte Carlo de una probabilidad es ≈0.2 puntos porcentuales (≈0.6 con 10,000).",
            "Versión 2 (posesión a posesión): cada posesión parte de una posición de campo (propia corta / normal / larga) según tablas empíricas 2022–2025 y termina en TD, gol de campo, pérdida de balón o nada; la pérdida cambia la posición de campo de la siguiente posesión del rival; el equipo que pierde por 9+ en el último cuarto arriesga más (más TD y más pérdidas); los jugadores en duda se sortean por escenario según su probabilidad de jugar. Ritmo = posesiones esperadas; zona roja y equipos especiales entran por los ratings.",
            "Evaluación de la simulación v2 frente a la original (3,000 simulaciones por partido, prueba): Brier 0.2182 vs 0.2184, cobertura del intervalo 80% del total 84% y del margen 81%. Es equivalente, no superior; se usa porque modela pérdidas, posición de campo y escenarios de disponibilidad.",
            "En cada escenario: (1) se perturba la expectativa de puntos de cada equipo con ruido normal bivariado; (2) se simula el número de posesiones; (3) cada posesión termina en TD (6 + PAT 94% o conversión de 2), gol de campo (3) o nada, con probabilidades que reproducen los puntos por posesión esperados; (4) si hay empate se simula la prórroga (en temporada regular puede terminar empatado).",
            "La varianza total y la correlación entre los puntos de ambos equipos se calibran con los residuos históricos del modelo (por semana de temporada: al inicio hay más incertidumbre). Un factor de escala adicional se elige por log-loss en las temporadas de validación.",
            "Resultados: probabilidad de victoria/empate, distribución del margen y del total, percentiles 10–90 y marcadores más probables.",
        ],
    },
    {
        "title": "6. Validación y precisión",
        "body": [
            "Backtest walk-forward: para cada semana los ratings usan sólo partidos anteriores; para cada temporada los coeficientes usan sólo temporadas anteriores.",
            "Hiperparámetros (vida media, λ, regularización, escala de dispersión) se eligen con temporadas de validación; las temporadas de prueba no intervienen en ninguna decisión.",
            "Métricas: error absoluto medio (MAE) de puntos por equipo, del margen y del total; Brier score y log-loss de la probabilidad de victoria; tabla de calibración (probabilidad predicha vs frecuencia observada).",
            "Comparación con modelos ingenuos: promedio de la liga y promedios simples de puntos anotados/permitidos.",
            "Pronósticos en vivo: cada pronóstico de un partido futuro se guarda con fecha y hora; el historial usa el último guardado ANTES del inicio del partido.",
            "Corrección (v2): el backtest original usaba el QB que realmente jugó y el clima observado. El backtest estricto usa el QB esperado (titular del partido anterior salvo baja en el reporte final; Questionable = mezcla según la tasa histórica de que juegue), clima observado con el ruido típico de un pronóstico (viento ±3.5 mph, temperatura ±3 °F) y nunca líneas de cierre en el modelo deportivo. Resultado del modelo original: Brier 0.2161 → 0.2183 y log-loss 0.6229 → 0.6281. Las métricas publicadas antes eran algo optimistas.",
            "Variables evaluadas y descartadas (no mejoraron la validación): pérdidas de balón esperadas del rival, jugadas explosivas separadas en pase y carrera, y enfrentamiento de pase profundo. Tampoco predicen errores más grandes, así que no se usan para ajustar la incertidumbre.",
        ],
    },
    {
        "title": "7. Nivel de confianza y estado",
        "body": [
            "Confianza base según la probabilidad del favorito: Alto ≥ 72%, Moderado ≥ 60%, Bajo < 60%. Baja un nivel si hay muestra pequeña (< 4 partidos en la temporada), QB titular en duda, clima desconocido o estadísticas faltantes.",
            "Se muestra junto a la frecuencia histórica de acierto de favoritos con probabilidad similar (fuera de muestra).",
            "Asterisco (*) 'puede perder el favorito': se marca cuando la probabilidad del favorito es menor a 60% o el QB titular de algún equipo está en duda. En las temporadas de prueba, los favoritos por debajo de 60% perdieron el 43% de las veces, contra 27% por encima. No es una predicción de sorpresa: indica que el resultado está abierto.",
            "Estado 'Confirmado': reporte oficial de lesiones publicado para ambos equipos, QB titulares sin duda y clima conocido. En otro caso, 'Preliminar'.",
        ],
    },
    {
        "title": "8. Versión 2: modelos evaluados y decisiones",
        "body": [
            "Todos los modelos se evalúan en los mismos 1,362 partidos de prueba (2022–2026) con información previa al juego; las decisiones se toman en validación (2019–2021). Una mejora sólo se declara superior si la prueba pareada partido a partido da |z| ≥ 1.96.",
            "Modelo original (referencia): Brier 0.2183, log-loss 0.6281, acierto 65.3%.",
            "Modelo deportivo v2 (original + bajas individuales por unidad): Brier 0.2178, log-loss 0.6273. Ligeramente mejor pero NO significativo (z = −0.34); en validación fue ligeramente peor. Se usa como componente deportivo porque incorpora bajas individuales con coeficientes medidos, no porque haya demostrado superioridad.",
            "Ridge ampliado con cruces no lineales y equipos especiales, Bayesiano, regresión logística, Elo ajustado, XGBoost y LightGBM: ninguno supera al original; XGBoost y LightGBM son significativamente peores. El ensamble elegido en validación (Bayes + Elo + LightGBM con calibración Platt) tampoco supera al original en prueba, así que no se usa.",
            "Mercado sin margen (líneas de consenso de cierre): Brier 0.2124, log-loss 0.6143, acierto 66.8%. Es significativamente mejor que el original (z = −2.65) y que el deportivo v2 (z = −2.46).",
            "Versión informada por el mercado: regresión logística sobre logit(deportiva) y logit(mercado), ajustada sólo en validación (pesos 0.18 y 0.91). Prueba: Brier 0.2135, log-loss 0.6170. Mejora al deportivo v2 con z = −1.81 (no concluyente al 5%) y es equivalente al mercado solo (z = +1.25 a favor del mercado). Es la probabilidad final publicada porque fue la elegida en validación; la app no afirma que supere al mercado.",
            "En 2026 (temporada en curso) el modelo original tuvo mejor Brier que el mercado (0.2121 vs 0.2151): los resultados por temporada varían y se muestran en Auditoría.",
        ],
    },
    {
        "title": "9. Lesiones v2: valor individual y escenarios",
        "body": [
            "Probabilidad de jugar medida en 28,396 designaciones oficiales 2016–2026 enlazadas con snaps: Questionable juega 67.6% (QB 47.6%), Doubtful 0.9%, Out 0%. Un jugador en duda entra como mezcla de escenarios con esas probabilidades; sólo las bajas oficiales cuentan como confirmadas.",
            "Valor de cada jugador = su participación de los últimos 3 partidos por unidad: línea ofensiva (snaps), receptores/corredores (participación en objetivos y acarreos), frente defensivo (participación en presiones) y secundaria (participación en coberturas). El suplente se asume como el resto de la unidad.",
            "Los coeficientes (puntos por unidad perdida) se calibran sobre los residuos del modelo original con signo restringido: línea ofensiva −0.38/−0.81, receptores/corredores −1.51/−0.49, frente defensivo rival +0.98, cobertura rival +5.98. La mejora que aportan es mínima y no significativa.",
        ],
    },
    {
        "title": "10. Detector de sorpresas, enfrentamientos y agente crítico",
        "body": [
            "Índice de vulnerabilidad = probabilidad final calibrada de que gane el no favorito (0–100). Partido parejo: favorito < 55%; favorito ligero: < 62%; favorito: < 75%; favorito claro: ≥ 75%.",
            "Detector de factores (volatilidad, tendencia, suerte en el marcador, dependencia de un jugador, pérdidas, bajas, cruces tácticos, diferencia con el mercado): en prueba NO mejoró a la probabilidad calibrada (log-loss 0.6206 vs 0.6164). Regla < 60%: recall 46%, precisión 43%, falsas alarmas 31%. Detector: recall 78%, precisión 38%, falsas alarmas 63%. Se muestra sólo como contexto y no cambia probabilidades.",
            "Enfrentamientos tácticos: cada ventaja se reporta con magnitud en desviaciones estándar, intervalo de 90% y puntos esperados aproximados. Sólo se declara ventaja si |magnitud| > 1.645 × error estándar; si no, 'dentro del margen de incertidumbre'.",
            "Agente crítico: busca contradicciones (mercado vs modelo, modelos que eligen otro ganador, movimiento de línea hacia el no favorito), información faltante y escenarios que cambiarían el ganador. Nunca modifica probabilidades.",
            "Nivel de incertidumbre: Alta si el favorito tiene < 58%, el crítico lo declara incierto o faltan 2+ datos; Media si < 70%, hay contradicciones o el mercado difiere ≥ 8 pp; Baja en otro caso.",
        ],
    },
    {
        "title": "11. Clima: viento, frío y lluvia",
        "body": [
            "Viento (mph por encima de 10) y frío (°F por debajo de 40) son variables del modelo de puntos desde la versión 1, con coeficientes calibrados.",
            "Lluvia: la descripción del clima de cada partido publicada por nflverse (p. ej. 'Rain Temp: 53° F') marca 112 partidos al aire libre con lluvia entre 2019 y 2026. En ellos el total real quedó 6.7 ± 1.2 pts por debajo de la proyección del modelo deportivo; sin precipitación, −0.2.",
            "Validación: el coeficiente estimado sólo con 2019–2021 (−4.6 pts, 41 partidos) redujo el error absoluto del total en los 71 partidos con lluvia de 2022–2026 de 12.2 a 10.3 pts (prueba pareada z = −4.2). Se adopta; en producción se usa el estimado con todas las temporadas.",
            "En vivo: ajuste = coeficiente × probabilidad de precipitación del pronóstico durante el partido (Open-Meteo o weather.gov; con MET Norway, la fracción de horas con ≥0.1 mm), repartido igual entre ambos equipos. Mueve el total y casi no cambia la probabilidad de victoria: en la historia la lluvia no comprimió el margen.",
            "Nieve (≤33 °F con precipitación): 18 partidos, residuo +0.3 ± 2.8 pts, sin efecto medible; no se ajusta. Partidos ya jugados: no se aplica la lluvia observada (sería información posterior).",
            "Limitación: la evaluación usa la lluvia observada, como si el pronóstico fuera perfecto. En vivo la ganancia es menor cuanto más incierto es el pronóstico.",
        ],
    },
    {
        "title": "12. Operación y auditoría",
        "body": [
            "Actualización automática cada NFLPP_AUTO_UPDATE_HOURS horas; cada fuente registra fecha, filas y estado. Si una fuente falla se conserva el último dato válido y se muestra una alerta; si un dato supera su antigüedad máxima (p. ej. lesiones ESPN 12 h, líneas 12 h) se marca como desactualizado.",
            "Cada pronóstico de un partido futuro se guarda como versión nueva cuando cambian sus datos (modelo, probabilidades deportiva/mercado/final/original, estado). La precisión en vivo usa la última versión anterior al inicio y se reporta por versión de modelo, separada del backtest.",
        ],
    },
]
