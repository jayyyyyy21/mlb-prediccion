# NFL PREDICTOR PRO

Aplicación web para pronosticar partidos de la NFL con estadísticas avanzadas, ratings ajustados por rival,
simulación Monte Carlo y validación histórica fuera de muestra. El **modelo deportivo no usa cuotas de apuestas**
(un test verifica que ninguna columna de mercado entra a sus variables). La versión 2 añade, por separado, una
probabilidad de mercado sin margen y una versión informada por el mercado, y sólo las combina porque la combinación
se eligió en validación y se audita en prueba (ver **Versión 2**).

Responde cuatro preguntas por partido:

1. ¿Cuántos puntos debería anotar cada equipo contra la defensa específica de su rival?
2. ¿Qué equipo tiene mayor probabilidad estadística de ganar?
3. ¿Qué ventajas tácticas y lesiones pueden decidir el resultado?
4. ¿Qué tan confiable es el pronóstico según los datos disponibles y el desempeño histórico del modelo?

## Arquitectura

| Capa | Implementación |
|---|---|
| Frontend | HTML + JS sin build (`app/static`), Chart.js; oscuro, responsive, en español |
| Backend | FastAPI (`app/main.py`), API REST |
| Base de datos | SQLite (`data/nfl.db`): datos agregados, fecha de actualización por fuente, registro de pronósticos |
| Motor | `ratings.py` (ridge ajustado por rival) → `model.py` (proyección de puntos) → `injuries.py` → `simulate.py` (Monte Carlo) |
| Validación | `backtest.py` (walk-forward, validación/prueba separadas, comparación con modelos de referencia) |
| Versión 2 | `pregame.py` (información previa al partido, disponibilidad), `v2features.py`, `ensemble.py` (modelos candidatos, evaluación), `v2model.py` (entrenamiento), `market.py` + `sources/odds.py` (mercado), `live_v2.py`, `critic.py`, `v2api.py` (Radar, Mercado, Auditoría) |

## Instalación y uso

```bash
cd nfl_predictor_pro
pip install -r requirements.txt
python -m app.cli init      # descarga 2016→hoy (~200 MB), calibra el modelo y evalúa la versión 2 (~6 min)
python -m app.cli serve     # http://localhost:8000
```

Otros comandos: `python -m app.cli update` (datos nuevos), `python -m app.cli backtest` (recalibrar),
`python -m app.cli evaluate` (reentrenar y evaluar la versión 2),
`python -m app.cli predict --week 9` (pronósticos en consola), `python -m pytest tests`.

El servidor actualiza los datos cada 3 horas (`NFLPP_AUTO_UPDATE_HOURS`) y recalcula los pronósticos de la
semana en curso; también hay un botón **Actualizar** en la interfaz (`POST /api/update`).

## Fuentes de datos

Ninguna fuente obligatoria requiere API key. The Odds API (más casas de apuestas) es opcional y usa `NFLPP_ODDS_API_KEY`.

| Fuente | Uso | Condiciones |
|---|---|---|
| [nflverse-data](https://github.com/nflverse/nflverse-data) | Calendario, resultados, play-by-play (EPA, success rate), reporte oficial de lesiones, snaps, rosters | CC-BY 4.0 (atribuir a nflverse) |
| FTN Data vía nflverse | Blitz y pass rushers (desde 2022) | CC-BY-SA 4.0 |
| ESPN (endpoints públicos) | Estado de lesiones entre reportes oficiales, depth chart de QBs y líneas de DraftKings (apertura y actual); marcados como **no oficiales** | Endpoint no documentado; uso personal, puede cambiar |
| [The Odds API](https://the-odds-api.com) (opcional) | Moneyline, spread y total de varias casas | Requiere clave propia (`NFLPP_ODDS_API_KEY`) |
| [Open-Meteo](https://open-meteo.com), [weather.gov](https://www.weather.gov/documentation/services-web-api) y [MET Norway](https://api.met.no) | Pronóstico del clima en estadios abiertos (weather.gov y met.no como respaldo; met.no cubre sedes internacionales) | Gratis; Open-Meteo para uso no comercial; met.no CC BY 4.0 y pide identificar la app (`NFLPP_CONTACT` opcional) |

NFL.com y Pro Football Reference no ofrecen API abierta; sus términos prohíben el scraping, así que no se
consultan directamente (nflverse publica datos equivalentes con licencia abierta).

**Escudos:** los logos de la NFL son marcas registradas. Por defecto se muestran insignias con las siglas y
colores del equipo. Si cuenta con autorización, active `NFLPP_SHOW_LOGOS=true`.

### Variables de entorno

| Variable | Defecto | Descripción |
|---|---|---|
| `NFLPP_N_SIMS` | 50000 | Simulaciones por partido (mínimo 10,000) |
| `NFLPP_ODDS_API_KEY` | — | Opcional: activa The Odds API para el consenso de varias casas |
| `NFLPP_SEASON` | automática | Temporada actual |
| `NFLPP_FIRST_SEASON` | 2016 | Primera temporada descargada |
| `NFLPP_WEATHER` | true | Consultar Open-Meteo |
| `NFLPP_SHOW_LOGOS` | false | Mostrar escudos (sólo con autorización) |
| `NFLPP_AUTO_UPDATE_HOURS` | 3 | Frecuencia de actualización automática (0 = desactivada) |
| `NFLPP_DATA_DIR` | `./data` | Carpeta de datos |

## Metodología (resumen)

La explicación completa, con fórmulas, está en la pestaña **Metodología** (`app/methodology.py`).

1. **Ratings ajustados por rival.** Para cada métrica `y(ofensiva A, defensa B) = μ + off[A] + def[B] + h·localía`,
   regresión ridge ponderada (decaimiento exponencial, vida media de 10 semanas; λ = 4 partidos de regresión a la media).
2. **Proyección de puntos.** Regresión ridge sobre 17 variables: puntos ajustados, forma reciente, EPA esperado
   (pase/carrera de A contra lo que permite B, ponderado por tendencia de pase), puntos por posesión × posesiones,
   success rate, capturas, pérdidas, explosivas, zona roja, localía, descanso, zona horaria, distancia, viento, frío,
   cambio de QB y nivel del QB. La localía no se asume: su efecto es un coeficiente estimado (~+0.8 pts por equipo).
3. **Quarterback y lesiones.** El QB titular esperado sale del depth chart de ESPN y de las bajas aplicadas. Su efecto
   entra por dos variables calibradas en el backtest: el nivel del QB (EPA/dropback encogido) y el cambio respecto a
   los QBs que jugaron los partidos anteriores del equipo (cubre bajas, regresos y cambios de titular). Para el resto
   de posiciones sólo cuentan las bajas confirmadas (reporte oficial *Out*, IR/PUP/NFI, suspensión);
   *Doubtful/Questionable* se muestran como escenario. Su impacto es valor posicional a priori × % de snaps recientes
   (no calibrado; se indica).
4. **Monte Carlo.** 50,000 partidos simulados (v2: posesión a posesión con posición de campo y pérdidas) por posesiones (TD/FG/nada) con ruido calibrado con residuos históricos;
   incluye prórroga y empates.
5. **Validación walk-forward.** Ratings con datos previos a cada semana, coeficientes con temporadas previas.
   Hiperparámetros elegidos en 2019–2021; métricas de prueba en 2022–2026:

| Modelo (prueba, 1,275 partidos) | MAE pts/equipo | MAE margen | Brier | Acierto |
|---|---|---|---|---|
| NFL Predictor Pro | 7.29 | 9.78 | 0.218 | 65.1% |
| Promedios simples PF/PC | 7.70 | 10.38 | 0.235 | 60.3% |
| Promedio de la liga | 7.82 | 10.84 | 0.247 | 54.8% |

Sin las variables de QB, el mismo modelo obtiene MAE 7.35 y Brier 0.221 en la prueba. Se evaluaron y descartaron
(no mejoraron la validación) las pérdidas esperadas del rival, las explosivas separadas en pase/carrera y el
enfrentamiento de pase profundo.

Limitaciones de esta tabla (versión 1): usa el QB titular real de cada partido y el clima registrado, por lo que es
algo optimista. La versión 2 corrige esa fuga (abajo).

## Versión 2

Mismos 1,362 partidos de prueba (2022–2026) para todos, con información previa al juego (QB esperado, no el que
jugó; clima con ruido de pronóstico; el modelo deportivo nunca ve líneas). Decisiones tomadas en 2019–2021.
Significancia: prueba pareada de log-loss por partido (|z| ≥ 1.96).

| Modelo | Brier | Log-loss | Acierto | vs original |
|---|---|---|---|---|
| Original (v1, backtest estricto) | 0.2183 | 0.6281 | 65.3% | referencia |
| Deportivo v2 (bajas individuales) | 0.2178 | 0.6273 | 65.3% | equivalente (z = −0.34) |
| Ensamble elegido en validación | 0.2194 | 0.6313 | 64.8% | equivalente, peor (z = +0.91) |
| XGBoost / LightGBM | 0.2228 / 0.2229 | 0.639 | 63.7% / 64.0% | peores (z ≈ +2.8) |
| Elo ajustado | 0.2221 | 0.6361 | 63.1% | equivalente, peor |
| Mercado sin margen (cierre) | 0.2124 | 0.6143 | 66.8% | **mejor (z = −2.65)** |
| Deportivo v2 + mercado (final) | 0.2135 | 0.6170 | 66.5% | mejor en el límite (z = −1.96) |

- El backtest anterior era optimista: el original pasa de Brier 0.2161 / log-loss 0.6229 (retrospectivo) a 0.2183 / 0.6281 (estricto).
- La probabilidad final combina deportivo y mercado con pesos ajustados en validación. En prueba equivale al mercado
  solo (z = +1.25 a favor del mercado) y mejora al deportivo con z = −1.81: no se presenta como superior al mercado.
- El detector de sorpresas no mejoró a la probabilidad calibrada (log-loss 0.6206 vs 0.6164); se muestra sólo como contexto.
- Clima: además de viento y frío, la lluvia baja el total ~6.7 ± 1.2 pts (112 partidos con lluvia según la descripción
  del clima de nflverse). Estimado en validación, redujo el error del total en partidos con lluvia de prueba de 12.2 a
  10.3 pts (z = −4.2). En vivo se aplica × probabilidad de precipitación del pronóstico; la nieve no mostró efecto.
- Simulación por posesiones v2: equivalente a la original (Brier 0.2182 vs 0.2184), con cobertura del 80% de 84% (total) y 81% (margen).
- Pestañas nuevas: **Radar de Underdogs**, **Inteligencia de Mercado**, **Auditoría de Predicciones**. Cada pronóstico
  muestra probabilidad deportiva, de mercado, final y de empate, índice de vulnerabilidad, escenarios, movimiento de
  línea, argumentos del agente crítico, nivel de incertidumbre, calidad de datos y fuentes.

## API

`GET /api/status`, `/api/weeks`, `/api/predictions?season=&week=`, `/api/game/{game_id}`, `/api/compare?a=&b=`,
`/api/team/{team}`, `/api/ratings`, `/api/history`, `/api/methodology`, `/api/export?fmt=csv|json`,
`/api/export/game/{game_id}`, `/api/radar`, `/api/market`, `/api/audit`, `/api/audit/game/{game_id}`;
`POST /api/simulate`, `POST /api/update`. Documentación interactiva en `/docs`.
