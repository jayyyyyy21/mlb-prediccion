# UCL Prediction Engine

Aplicación web de pronósticos estadísticos para la **UEFA Champions League**, basada en datos reales y
verificables, con incertidumbre explícita y validación cronológica. No elige favoritos por reputación:
todo sale de un modelo cuantitativo ajustado por calidad de rivales, y cada número indica si es
**observado**, **estimado por el modelo** o **no confirmado**.

```
ucl-prediction-engine/
├── backend/            FastAPI + SQLAlchemy + modelos (Python)
│   ├── app/providers/  ESPN, Open-Meteo, API-Football (opcional)
│   ├── app/models/     Modelo jerárquico, Dixon-Coles, binomial negativa, Monte Carlo, backtest
│   ├── app/services/   Ingesta, perfiles, táctica, bajas, oportunidades, pronósticos
│   └── tests/
├── frontend/           React + TypeScript + Vite + Recharts
├── Dockerfile          Imagen única (frontend compilado servido por FastAPI)
└── docker-compose.yml  App + PostgreSQL
```

## Puesta en marcha

### Con Docker (PostgreSQL)

```bash
cd ucl-prediction-engine
API_FOOTBALL_KEY=xxxx ADMIN_TOKEN=secreto docker compose up -d --build
# Primera carga de datos (≈5 min) y validación del modelo (≈10–15 min):
docker compose exec app python -m app.cli ingest
docker compose exec app python -m app.cli backtest
docker compose exec app python -m app.cli predict
# → http://localhost:8000
```

### Local (SQLite por defecto)

```bash
cd ucl-prediction-engine/backend
pip install -r requirements.txt
cp .env.example .env              # edita DATABASE_URL / API_FOOTBALL_KEY / ADMIN_TOKEN
python -m app.cli ingest          # descarga histórico desde HISTORY_FROM (2021-08) y cuotas de cierre
python -m app.cli backtest        # elige hiperparámetros en validación y evalúa en prueba
python -m app.cli predict         # pronósticos de los próximos 60 días
uvicorn app.main:app --port 8000

cd ../frontend
npm install
npm run dev                       # http://localhost:5173 (proxy /api → :8000)
```

`python -m app.cli ingest --quick` hace una actualización rápida (mes actual, alineaciones, clima,
cuotas, bajas). Con `REFRESH_INTERVAL_MIN>0` el servidor la ejecuta automáticamente y recalcula los
pronósticos; también `POST /api/admin/refresh` con cabecera `X-Admin-Token`.

## Fuentes de datos

| Fuente | Estado | Qué aporta |
|---|---|---|
| ESPN (`site.api.espn.com`, sin clave) | Conectada | Calendario UCL, resultados, tiros, tiros a puerta, córners, posesión, faltas; boxscore detallado (pases, centros, balones largos, entradas, intercepciones, despejes); formaciones; alineaciones por partido; cuotas publicadas (DraftKings). Ligas: las domésticas de los 36 equipos que cubre ESPN + UEL, UECL y fases previas. |
| Open-Meteo (sin clave) | Conectada | Temperatura, lluvia, viento y altitud del estadio. |
| football-data.co.uk (CSV públicos) | Conectada | Cuotas de cierre históricas (preferente Pinnacle) de 15 ligas domésticas desde 2021: ~23.500 partidos emparejados con ESPN. Se usan para medir el modelo contra el mercado, estimar la combinación modelo + mercado y la recalibración. |
| Transfermarkt (páginas públicas, sin clave) | Conectada | Lesiones (motivo, desde, regreso previsto), sanciones con la competición a la que aplican y jugadores no inscritos en la lista UCL. Se descarga como mucho cada 6 h, con pausas entre peticiones. Son bajas *reportadas*, no partes médicos oficiales. |
| API-Football (api-sports.io) | Opcional (`API_FOOTBALL_KEY`) | Segunda fuente de lesiones y sanciones. |
| xG real (Opta / StatsBomb / Understat / FBref) | **No conectado** | Requieren licencia o bloquean el acceso automatizado. Se usa un **xG‑proxy** basado en tiros a puerta y se etiqueta como tal. |

Ligas domésticas no cubiertas por ESPN (p. ej. Chequia, Eslovaquia, Azerbaiyán, Ucrania): esos equipos
solo tienen datos europeos, se agrupan por país y su confianza se marca como **Baja**.

Control de calidad: ESPN publica a veces estadísticas ausentes como ceros (frecuente en fases previas);
esos partidos conservan el resultado pero sus estadísticas se descartan.

## Modelo

1. **Fuerza de equipos (GLM de Poisson penalizado, jerárquico)** para goles, córners, tiros a puerta y
   tiros: `log E[y] = c + h·local + (A_liga + a_equipo) − (D_liga + d_equipo) + γ·covariables`.
   Los niveles de liga se identifican con los cruces europeos; las desviaciones de equipo se encogen
   hacia su liga (L2) para evitar sobreajuste. Ponderación temporal exponencial.
2. **Goles**: objetivo = mezcla de goles reales y xG‑proxy (peso elegido en validación) + corrección
   **Dixon‑Coles** de marcadores bajos (ρ estimado por máxima verosimilitud).
3. **Covariables estimadas de los datos** (no supuestos): descanso corto (≤3 días) de cada equipo,
   partido de competición europea, fase previa.
4. **Córners y tiros a puerta**: binomial negativa con sobredispersión estimada; el total se calibra
   hacia la media europea reciente con un peso elegido en validación (el reparto entre equipos se
   conserva, que es donde está la señal predictiva).
5. **Posesión**: regresión ridge sobre logit(posesión).
6. **Incertidumbre**: aproximación de Laplace (inversa del hessiano) → bandas p10–p90.
7. **Monte Carlo**: 20.000 simulaciones por partido (goles, córners, tiros a puerta).
8. **Bajas** (Transfermarkt + alineaciones ESPN): «Baja» si el regreso previsto es posterior al partido o
   la lesión es larga; «Duda» si no hay fecha o el regreso es justo antes (cuenta al 50%); las sanciones de
   otras competiciones no aplican en Champions. Multiplicador ofensivo según la cuota de goles+asistencias y tiros del jugador ausente
   (supuesto explícito: el sustituto recupera el 50%). Rumores nunca alteran el modelo.
9. **Recalibración** (elegida en validación): 1X2 con q ∝ p^a·e^(b·empate); más de 2,5 y ambos marcan con
   Platt. Corrige que el modelo bruto sea demasiado prudente con los favoritos.
10. **Combinación con el mercado**: q ∝ p_modelo^w · p_mercado^(1−w), con w estimado en validación con los
    partidos que tienen cuotas de cierre. Si un partido no tiene cuotas, se usa el modelo recalibrado.
    La app muestra siempre las cuatro versiones: modelo, recalibrado, mercado y final.
11. **Ajuste táctico por estilo** (rendimiento frente a rivales de perfil de posesión similar, encogido):
   solo se activa si mejora la validación.

### Validación

`python -m app.cli backtest` hace walk‑forward semanal sobre partidos de UCL/UEL/UECL:
hiperparámetros elegidos en **validación (2025)**, métricas reportadas en **prueba (2026)** sin tocar.
Log loss, Brier, RPS, calibración (ECE y gráficas) y MAE, contra una referencia ingenua y contra el
mercado cuando hay cuotas verificadas. Resultados en la pantalla **Validación del modelo**.

Resultado del backtest ejecutado el 08/12/2026 (validación: 09/2022 → 12/2025; prueba: 459 partidos de
UCL/UEL/UECL, 20/01/2026 → 26/11/2026, no usados para elegir nada). Log loss 1X2 (menor = mejor):

| | Europa con cuotas (455) | Ligas domésticas con cuotas (3.752) |
|---|---|---|
| Modelo sin ajustar | 0,920 | 0,987 |
| Modelo recalibrado | 0,911 | 0,987 |
| **Mercado (cuotas de cierre)** | **0,893** | **0,968** |
| Final (modelo + mercado) | 0,893 | 0,968 |
| Referencia ingenua (frecuencias) | 1,019 (459 partidos) | — |

- La recalibración mejora el modelo en Europa (0,923 → 0,914 en los 459 partidos; error de calibración
  4,9 % → 3,2 %).
- El mercado de cierre es más preciso que el modelo. En validación (14.327 partidos con cuotas) el peso
  óptimo del modelo en la combinación fue prácticamente 0, así que cuando hay cuotas la probabilidad final de
  1X2 y goles es la del mercado y el detector de oportunidades devuelve NO BET. El modelo se sigue mostrando
  como estimación independiente.
- Ampliar el historial de 2024 a 2021 no mejoró la prueba (0,919 → 0,923 en 1X2, dentro del ruido); sirvió
  para validar con tres temporadas y estimar la combinación con miles de partidos.
- Córners +9,5 (0,680 vs 0,689), tiros a puerta +8,5 (0,650 vs 0,663) y posesión (MAE 6,8 vs 9,1 pp)
  siguen superando a la referencia; ambos marcan queda igual que la referencia (0,690).

## API

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/api/matches?from=&to=&team=` | Calendario UCL con resumen de pronóstico |
| GET | `/api/matches/{id}` | Pronóstico completo (predicción, táctica, estadísticas, bajas, oportunidades, transparencia) |
| GET | `/api/matches/{id}/history` | Versiones del pronóstico y motivo de cada actualización |
| GET | `/api/teams`, `/api/teams/{id}` | Equipos UCL y perfil estadístico |
| GET | `/api/standings` | Clasificación de la fase de liga |
| GET | `/api/backtest` | Último backtest |
| GET | `/api/status` | Integraciones, frescura de datos, errores |
| POST | `/api/admin/refresh?full=` | Actualización (cabecera `X-Admin-Token`) |
| POST | `/api/admin/availability` | Alta manual de una baja (`confirmed`/`probable`/`rumor`) con fuente |

## Limitaciones conocidas

- Sin xG real, sin datos de balón parado, errores defensivos, PPDA real ni minutos por jugador.
- El total de córners tiene poca señal predecible; el backtest lo muestra y el detector de
  oportunidades lo penaliza.
- Cuotas solo cuando ESPN las publica (1X2 y una línea de goles). El valor nunca se evalúa sin cuota.
- Pronósticos estadísticos, no garantías ni consejo de apuesta.

## Página estática (sin servidor)

```bash
cd backend && python -m app.export_static --out /tmp/snap
cd ../frontend && VITE_STATIC=1 npx vite build --outDir /tmp/dist
python ../scripts/single_file.py /tmp/snap /tmp/dist /tmp/ucl.html   # un solo HTML con datos y escudos
```
La página muestra siempre la fecha de la instantánea: no se actualiza en vivo.
