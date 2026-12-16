"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { Empty, ErrorBox, Kpi, Loading, ResultBadge, Section, Table } from "@/components/ui";
import { type Pred, STATS, num, pct, todayET, useApi } from "@/lib/api";

export default function History() {
  const end0 = todayET();
  const start0 = new Date(new Date(end0 + "T12:00:00").getTime() - 30 * 864e5).toISOString().slice(0, 10);
  const [start, setStart] = useState(start0);
  const [end, setEnd] = useState(end0);
  const [stat, setStat] = useState("");
  const [result, setResult] = useState("");
  const [player, setPlayer] = useState("");
  const q = new URLSearchParams({ start, end, ...(stat && { stat }), ...(result && { result }), ...(player && { player }) }).toString();
  const { data, error } = useApi<{ items: Pred[] }>(`/api/history?${q}`);
  const s = useMemo(() => {
    const g = (data?.items ?? []).filter((p) => p.hit != null);
    const hits = g.filter((p) => p.hit).length;
    return { n: data?.items.length ?? 0, graded: g.length, hits, rate: g.length ? hits / g.length : null,
      exp: g.length ? g.reduce((a, p) => a + p.probability, 0) / g.length : null };
  }, [data]);
  return (
    <>
      <h1 className="mb-4 text-2xl font-bold">Historial de predicciones</h1>
      <div className="card mb-6 flex flex-wrap gap-3 p-4 text-sm">
        <label className="flex flex-col gap-1"><span className="text-xs text-ink-3">Desde</span><input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></label>
        <label className="flex flex-col gap-1"><span className="text-xs text-ink-3">Hasta</span><input type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></label>
        <label className="flex flex-col gap-1"><span className="text-xs text-ink-3">Estadística</span>
          <select value={stat} onChange={(e) => setStat(e.target.value)}><option value="">Todas</option>{STATS.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}</select></label>
        <label className="flex flex-col gap-1"><span className="text-xs text-ink-3">Resultado</span>
          <select value={result} onChange={(e) => setResult(e.target.value)}>
            <option value="">Todos</option><option value="hit">Acertadas</option><option value="miss">Falladas</option><option value="pending">Pendientes</option><option value="void">Anuladas</option>
          </select></label>
        <label className="flex flex-col gap-1"><span className="text-xs text-ink-3">Jugador</span><input value={player} onChange={(e) => setPlayer(e.target.value)} /></label>
      </div>
      <div className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-4">
        <Kpi label="Predicciones" value={s.n} /><Kpi label="Con resultado" value={s.graded} />
        <Kpi label="Acierto real" value={pct(s.rate)} hint={`${s.hits} acertadas`} />
        <Kpi label="Probabilidad media asignada" value={pct(s.exp)} hint="Debe parecerse al acierto real si el modelo está calibrado" />
      </div>
      <Section title="Detalle">
        {error ? <ErrorBox error={error} /> : !data ? <Loading /> : data.items.length ? (
          <Table dense head={["Fecha", "Jugador", "Prop", "Prob.", "Proyección", "Real", "Resultado"]} rows={data.items.map((p) => [
            p.date, <Link key="p" href={`/prediccion/${p.id}`} className="hover:underline">{p.player_name}</Link>, p.label, pct(p.probability),
            num(p.projection), p.actual ?? "—", <ResultBadge key="r" hit={p.hit} voidReason={p.void_reason} locked={p.locked} />])} />
        ) : <Empty>No hay predicciones en este rango.</Empty>}
      </Section>
    </>
  );
}
