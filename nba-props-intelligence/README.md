# NBA PROPS INTELLIGENCE

Aplicación de predicción estadística de rendimientos individuales en la NBA (puntos, rebotes, asistencias,
tapones, robos, triples, rebotes ofensivos/defensivos, combinadas, dobles-dobles y triples-dobles).
**No usa cuotas, momios, líneas de casas de apuestas, popularidad ni pronósticos de terceros.**
Las respuestas de ESPN incluyen bloques de cuotas: se eliminan al recibirlas y nunca se guardan (`sources/espn.py::strip_betting`).

```
backend/   Python + FastAPI + SQLAlchemy (PostgreSQL o SQLite) + NumPy/SciPy/pandas/scikit-learn/XGBoost
frontend/  Next.js 16 + React 19 + TypeScript + Tailwind 4 + Recharts, instalable como PWA
```

## Puesta en marcha

### Con Docker (PostgreSQL)
```bash
cp .env.example .env            # define POSTGRES_PASSWORD y ADMIN_TOKEN
docker compose up -d --build
# carga inicial: dos temporadas de boxscores, backtest y primera jornada
docker compose exec backend python -m app.cli backfill 2025-10-20 2026-06-25
docker compose exec backend python -m app.cli backfill 2026-10-01 $(date +%F)
docker compose exec backend python -m app.cli backtest 2025-12-01
docker compose exec backend python -m app.cli run
```
Abre http://localhost:3000. Con `ENABLE_SCHEDULER=1` el backend recalcula la jornada cada 30 min (9:00–23:30 ET),
ingiere resultados y califica cada hora, y repite el backtest y la calibración cada lunes.

### Local (SQLite)
```bash
cd backend && pip install -r requirements.txt
python -m app.cli backfill 2025-10-20 2026-06-25 && python -m app.cli backfill 2026-10-01 2026-12-15
python -m app.cli backtest 2025-12-01      # ~20 min
python -m app.cli run                      # jornada de hoy (hora del Este)
uvicorn app.api:app --port 8000
cd ../frontend && npm ci && npm run build && npm start   # BACKEND_URL=http://localhost:8000 por defecto
```
Pruebas: `cd backend && python -m pytest -q`.

## Fuentes de datos

| Fuente | Uso | Estado |
|---|---|---|
| ESPN (API pública del sitio) | Calendario, boxscores, jugada a jugada (tipo y distancia de cada tiro), plantillas, lesiones | Integrada |
| NBA — reporte oficial de lesiones | Referencia enlazada | Enlace (no se procesa el PDF) |
| NBA.com Stats (tracking, tipos de jugada) | Toques, posesión, asistencias potenciales, oportunidades de rebote | **No disponible**: stats.nba.com/cdn.nba.com rechazan las peticiones desde el servidor de desarrollo |
| Synergy, Cleaning the Glass | Tipos de jugada oficiales | **No disponible** (requieren suscripción/acceso autorizado) |
| Basketball Reference, PBP Stats, Dunks and Threes | — | No integradas (sin API autorizada) |

Lo que no está disponible se indica en la app (página «Fuentes») y **no se sustituye por datos inventados**.
Los tipos de jugada (penetración, corte, poste, putback, tiro tras bote, triple sin bote) son **aproximaciones**
derivadas del texto de la jugada a jugada de ESPN, y así se rotulan.

## Motor predictivo

1. **Variables a fecha** (`engine/features.py`): cada fila usa solo partidos anteriores (filtros recursivos desplazados).
   Tasas por minuto con decaimiento exponencial; tasas de liga por posición; lo que concede cada defensa (global, por
   posición, por zona y tipo de tiro); ritmo; descanso, back-to-back, kilómetros de viaje, cambio de zona horaria y altitud;
   producción vacante de compañeros ausentes y regreso de compañeros; racha de ausencias del propio jugador.
2. **Tasa base** con prior bayesiano gamma-Poisson hacia su posición; la vida media y la fuerza del prior se eligen por
   desviación de Poisson.
3. **Contexto por estadística**: compiten tasa base, GLM de Poisson y XGBoost; gana el de menor desviación en la partición
   cronológica final. Cada estadística tiene sus propias variables (p. ej. tapones ← frecuencia de ataques al aro del rival;
   robos ← pérdidas del rival; rebote defensivo ← fallos disponibles que genera el rival).
4. **Minutos**: Ridge vs XGBoost (por MAE fuera de muestra), condicionado al margen final y a la prórroga, más residuos
   empíricos fuera de muestra por tramo de minutos (capturan salidas por faltas o lesión).
5. **Monte Carlo** (`engine/simulate.py`), 50 000 simulaciones por jugador y partido: margen → minutos → conteos binomiales
   negativos con cópula gaussiana entre estadísticas, así que las combinadas y los dobles-dobles **no** suponen independencia.
   P = simulaciones exitosas / simulaciones totales.
6. **Calibración isotónica** por estadística, ajustada solo con el backtest cronológico.
7. **Riesgos** (`engine/analyze.py`): cada factor se cuantifica re-simulando con números aleatorios comunes y ese factor
   neutralizado. Paliza, reducción de minutos y faltas son probabilidades condicionadas dentro de la simulación. No hay
   penalizaciones manuales. Un prop que supera el 60 % sin contexto y cae por debajo con él se descarta y se explica por qué.
8. **Compañeros en duda**: se simulan los dos escenarios (juega / no juega) y se publica el menos favorable hasta que se confirme.

Reglas de publicación: probabilidad ≥ 60 % y tope del 99 % (nunca 100 %); se excluye a jugadores Out, Doubtful, en duda
(Day-To-Day/Questionable), suspendidos o inactivos; muestra mínima de 8 partidos (3 en la temporada actual), si no:
«Información insuficiente para generar una predicción confiable»; mínimo de 14 minutos proyectados; no se publican umbrales
triviales (por debajo del 60 % de la proyección). Por jugador y estadística se publican como máximo dos umbrales.

## Integridad y auditoría

- Las predicciones son inmutables: un recálculo crea una versión nueva y registra el motivo (p. ej. un compañero pasa a Out).
  Al empezar el partido queda bloqueada; un guardián de SQLAlchemy impide modificarla o borrarla. Cada versión guarda una huella SHA-256.
- Tras el partido solo se rellenan `actual`, `hit` o `void_reason` (si el jugador no jugó, se anula).
- «Rendimiento» muestra acierto, Brier, log loss, MAE/RMSE de la proyección y curvas de calibración por estadística,
  tramo, equipo y jugador, tanto de las predicciones reales como del backtest.

### Resultado del backtest walk-forward (30-nov-2025 → 14-dic-2026, 28 752 actuaciones)

Cada mes se predijo con modelos entrenados solo con datos anteriores, y se calibró solo con meses anteriores.

| Tramo publicado | n | Prob. media | Acierto real |
|---|---|---|---|
| 60–69.9 % | 96 814 | 65.0 % | 65.0 % |
| 70–79.9 % | 75 219 | 74.8 % | 74.6 % |
| 80–89.9 % | 82 967 | 84.8 % | 84.5 % |
| 90–94.9 % | 42 237 | 92.6 % | 92.3 % |
| 95–100 % | 25 175 | 96.8 % | 95.8 % |

Supuestos del backtest: se conocen los compañeros que no jugaron (en vivo esa información viene del reporte de lesiones) y
solo se evalúan jugadores que disputaron minutos. Por eso el acierto en vivo puede ser algo menor; la página
«Rendimiento» lo mide aparte con las predicciones reales.

## Limitaciones conocidas

- Sin datos de tracking de NBA.com ni de Synergy: no se modelan defensor asignado, dobles marcajes, toques ni asistencias
  potenciales. La app lo indica como «no evaluable».
- ESPN solo publica los estados «Out» y «Day-To-Day»; no hay probabilidades oficiales de que un jugador en duda juegue,
  por eso se publica el escenario menos favorable.
- Los titulares confirmados no se leen de una fuente oficial; el modelo usa la proporción reciente de titularidades.
- El análisis de 15 partidos con 50 000 simulaciones y re-simulaciones de riesgo tarda varios minutos en un solo núcleo.
