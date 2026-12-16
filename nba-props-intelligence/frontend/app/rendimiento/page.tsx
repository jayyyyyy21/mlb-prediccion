"use client";

import { CalibrationChart } from "@/components/charts";
import { Empty, ErrorBox, Kpi, Loading, Section, Table } from "@/components/ui";
import { num, pct, useApi } from "@/lib/api";

const STAT_NAMES: Record<string, string> = { pts: "Puntos", reb: "Rebotes", ast: "Asistencias", blk: "Tapones", stl: "Robos", tpm: "Triples", oreb: "Reb. of.", dreb: "Reb. def.", pra: "PTS+REB+AST", pr: "PTS+REB", pa: "PTS+AST", ra: "REB+AST", dd: "Doble-doble", td: "Triple-doble" };

function MetricRows(list: any[], key: string, label?: (k: string) => string) {
  return list.map((r) => [label ? label(r[key]) : r[key], r.n, pct(r.avg_probability), pct(r.hit_rate), num(r.brier, 4), num(r.log_loss, 4)]);
}
const HEAD = ["Grupo", "n", "Prob. media", "Acierto real", "Brier", "Log loss"];

export default function Performance() {
  const { data, error } = useApi<any>("/api/performance");
  const st = useApi<any>("/api/status");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading what="métricas" />;
  const live = data.live;
  const bt = data.backtest;
  const series = [
    ...(live.calibration?.length ? [{ name: "Predicciones publicadas", data: live.calibration, slot: 1 as const }] : []),
    ...(bt.calibrated?.calibration?.length ? [{ name: "Backtest (calibrado fuera de muestra)", data: bt.calibrated.calibration, slot: 2 as const }] : []),
  ];
  return (
    <>
      <h1 className="mb-2 text-2xl font-bold">Rendimiento y calibración del modelo</h1>
      <p className="mb-6 text-sm text-ink-2">Si el modelo asigna un 80 % a un conjunto amplio de predicciones, deberían cumplirse alrededor del 80 %. Las predicciones se guardan antes de cada partido y no se modifican después.</p>

      <Section title="Predicciones reales publicadas">
        <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-5">
          <Kpi label="Emitidas" value={live.emitted} /><Kpi label="Calificadas" value={live.graded} /><Kpi label="Anuladas" value={live.voided} hint="El jugador no jugó" />
          <Kpi label="Acierto" value={pct(live.overall?.hit_rate)} hint={`Prob. media ${pct(live.overall?.avg_probability)}`} />
          <Kpi label="Brier / Log loss" value={live.overall?.n ? `${num(live.overall.brier, 3)} / ${num(live.overall.log_loss, 3)}` : "—"} />
        </div>
        {live.note && <Empty>{live.note}</Empty>}
        {live.by_range && <div className="grid gap-4 lg:grid-cols-2">
          <Table dense head={HEAD} rows={MetricRows(live.by_range, "range", (k) => `${k} %`)} />
          <Table dense head={HEAD} rows={MetricRows(live.by_stat, "stat", (k) => STAT_NAMES[k] ?? k)} />
        </div>}
        {live.projection_errors && <div className="mt-4"><Table dense head={["Estadística", "n", "MAE", "RMSE", "Sesgo"]} rows={live.projection_errors.map((r: any) => [STAT_NAMES[r.stat] ?? r.stat, r.n, r.mae, r.rmse, r.bias])} /></div>}
        {live.by_player?.length > 0 && <div className="mt-4"><Table dense head={HEAD} rows={MetricRows(live.by_player.slice(0, 20), "player_name")} /></div>}
      </Section>

      <Section title="Curva de calibración" subtitle="Cada punto es un tramo de probabilidad; su tamaño indica cuántas predicciones contiene. La diagonal es la calibración perfecta.">
        {series.length ? <div className="card p-3"><CalibrationChart series={series} /></div> : <Empty>Aún no hay datos suficientes.</Empty>}
        {bt.calibrated?.calibration && <div className="mt-3"><Table dense head={["Tramo", "Prevista", "Observada", "n"]} rows={bt.calibrated.calibration.map((c: any) => [`${c.bin} %`, pct(c.predicted), pct(c.observed), c.n])} /></div>}
      </Section>

      <Section title="Backtest cronológico (walk-forward)" subtitle={bt.period ? `Del ${bt.period[0]} al ${bt.period[1]} · ${bt.player_games?.toLocaleString("es-MX")} actuaciones. Cada mes se predice con modelos entrenados solo con datos anteriores.` : undefined}>
        {bt.n === 0 ? <Empty>{bt.note}</Empty> : (
          <>
            <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
              <Kpi label="Umbrales evaluados" value={bt.raw?.overall?.n?.toLocaleString("es-MX")} />
              <Kpi label="Brier (bruta)" value={num(bt.raw?.overall?.brier, 4)} />
              <Kpi label="Brier (calibrada)" value={num(bt.calibrated?.overall?.brier, 4)} />
              <Kpi label="Acierto de los publicables (≥ 60 %)" value={pct(bt.calibrated?.published_like?.hit_rate)} hint={`Prob. media ${pct(bt.calibrated?.published_like?.avg_probability)} · n=${bt.calibrated?.published_like?.n?.toLocaleString("es-MX")}`} />
            </div>
            {bt.calibrated && <div className="grid gap-4 lg:grid-cols-2">
              <Table dense head={HEAD} rows={MetricRows(bt.calibrated.by_range, "range", (k) => `${k} %`)} />
              <Table dense head={HEAD} rows={MetricRows(bt.calibrated.by_stat, "stat", (k) => STAT_NAMES[k] ?? k)} />
            </div>}
            <div className="mt-4"><Table dense head={["Estadística", "n", "MAE", "RMSE", "Sesgo"]} rows={(bt.projection_errors ?? []).map((r: any) => [STAT_NAMES[r.stat] ?? r.stat, r.n, r.mae, r.rmse, r.bias])} /></div>
          </>
        )}
      </Section>

      {st.data?.model && (
        <Section title="Selección de modelos" subtitle={`Entrenado hasta ${st.data.model.trained_through} con ${st.data.model.n_train?.toLocaleString("es-MX")} actuaciones. Se elige por estadística el modelo con menor desviación de Poisson en la partición cronológica final.`}>
          <Table dense head={["Estadística", "Elegido", "Base", "GLM Poisson", "XGBoost", "Dispersión r", "Vida media (partidos)"]}
            rows={Object.entries(st.data.model.stats).map(([k, m]: any) => [STAT_NAMES[k] ?? k, m.chosen.toUpperCase(), num(m.scores.base, 4), num(m.scores.glm, 4), num(m.scores.xgb, 4), m.dispersion_r, m.halflife_games])} />
          <p className="mt-2 text-sm text-ink-2">Minutos: {st.data.model.minutes.chosen.toUpperCase()} (MAE Ridge {num(st.data.model.minutes.scores.ridge_mae, 2)} · XGBoost {num(st.data.model.minutes.scores.xgb_mae, 2)}). Margen: pendiente {st.data.model.margin.slope}, ventaja local {st.data.model.margin.home_advantage} pts, desviación {st.data.model.margin.sd}.</p>
        </Section>
      )}
    </>
  );
}
