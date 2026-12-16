"use client";

import { ErrorBox, Loading, Section, Table } from "@/components/ui";
import { dateTime, num, useApi } from "@/lib/api";

const STAT_NAMES: Record<string, string> = { pts: "Puntos", tpm: "Triples", oreb: "Reb. ofensivos", dreb: "Reb. defensivos", ast: "Asistencias", stl: "Robos", blk: "Tapones" };

export default function Status() {
  const { data, error } = useApi<any>("/api/status");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading what="estado" />;
  return (
    <>
      <h1 className="mb-6 text-2xl font-bold">Fuentes de datos y transparencia del modelo</h1>
      <Section title="Fuentes activas">
        <Table dense head={["Fuente", "Estado", "Último éxito", "Último intento", "Mensaje"]} rows={data.sources.map((s: any) => [
          <a key="u" href={s.url} className="text-accent hover:underline" target="_blank" rel="noreferrer">{s.name}</a>,
          s.available ? <span key="a" className="text-good-text">● Disponible</span> : <span key="a" className="text-critical">■ No disponible</span>,
          dateTime(s.last_success), dateTime(s.last_attempt), s.message ?? ""])} />
        <p className="mt-2 text-sm text-ink-2">Partidos con boxscore: {data.data.games_ingested} · último: {dateTime(data.data.last_game)} · lesiones consultadas: {dateTime(data.data.injuries_fetched_at)}</p>
      </Section>
      <Section title="Fuentes no disponibles o no integradas" subtitle="Nunca se inventan datos de fuentes a las que no hay acceso.">
        <Table dense head={["Fuente", "Estado", "Detalle"]} rows={data.unavailable_sources.map((s: any) => [s.name, <span key="s" className="text-warning">▲ {s.status}</span>, s.detail])} />
      </Section>
      {data.model && <>
        <Section title="Efectos estimados del contexto" subtitle="Coeficientes del GLM de Poisson (escala logarítmica de la tasa por minuto). Positivo = aumenta la producción esperada. Estimados con datos, no fijados a mano.">
          <div className="grid gap-4 lg:grid-cols-2">
            {Object.entries(data.model.stats).map(([k, m]: any) => (
              <div key={k}><h3 className="mb-1 font-semibold">{STAT_NAMES[k] ?? k} <span className="text-xs font-normal text-ink-3">modelo elegido: {m.chosen.toUpperCase()}</span></h3>
                <Table dense head={["Variable", "Coeficiente"]} rows={m.coefficients.map((c: any) => [c.label, num(c.coef, 3)])} /></div>))}
          </div>
        </Section>
        <Section title="Correlación entre estadísticas (cópula)" subtitle="Correlación de los residuos condicionada a los minutos; se usa para simular conjuntamente las estadísticas combinadas.">
          <Table dense head={["", ...data.model.correlation.stats.map((s: string) => STAT_NAMES[s] ?? s)]}
            rows={data.model.correlation.matrix.map((r: number[], i: number) => [STAT_NAMES[data.model.correlation.stats[i]], ...r.map((v) => num(v, 2))])} />
        </Section>
      </>}
      <Section title="Últimas ejecuciones">
        <Table dense head={["Tarea", "Inicio", "Fin", "OK", "Resumen"]} rows={data.jobs.map((j: any) => [j.job, dateTime(j.started_at), dateTime(j.finished_at), j.ok == null ? "…" : j.ok ? "✓" : "✕", <span key="m" className="break-all text-xs text-ink-2">{(j.message ?? "").slice(0, 220)}</span>])} />
      </Section>
    </>
  );
}
