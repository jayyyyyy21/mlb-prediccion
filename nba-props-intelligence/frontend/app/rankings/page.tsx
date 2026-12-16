"use client";

import { useState } from "react";
import { DatePick } from "@/components/DatePick";
import { DiscardRow, PropCard } from "@/components/PropCard";
import { Empty, ErrorBox, Loading, Section } from "@/components/ui";
import { type Pred, todayET, useApi } from "@/lib/api";

const TABS: [string, string][] = [
  ["top_general", "Top 10 general"], ["points", "Puntos"], ["rebounds", "Rebotes"], ["assists", "Asistencias"],
  ["blocks", "Tapones"], ["steals", "Robos"], ["threes", "Triples"], ["combined", "Combinadas"],
  ["low_risk", "Menor riesgo"], ["discarded", "Descartados"],
];

export default function Rankings() {
  const [day, setDay] = useState(todayET());
  const [tab, setTab] = useState("top_general");
  const rk = useApi<Record<string, any>>(`/api/rankings?date=${day}`);
  const items: Pred[] = rk.data?.[tab] ?? [];
  return (
    <>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold">Rankings de la jornada</h1>
        <DatePick value={day} onChange={setDay} />
      </div>
      <div className="mb-6 flex flex-wrap gap-2" role="tablist">
        {TABS.map(([k, l]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}
            className={`rounded-full border px-3 py-1 text-sm ${tab === k ? "border-accent bg-accent/15 text-ink" : "border-line text-ink-2 hover:text-ink"}`}>{l}</button>
        ))}
      </div>
      <p className="mb-4 text-sm text-ink-2">
        Basado exclusivamente en el modelo estadístico, la calidad de la evidencia y las condiciones del partido. No se pondera la fama del jugador ni la popularidad del equipo.
      </p>
      {rk.error ? <ErrorBox error={rk.error} /> : !rk.data ? <Loading /> : tab === "discarded" ? (
        <Section title={`${items.length} descartes`} subtitle="Jugadores excluidos (lesión, muestra insuficiente, minutos) y props que no superan el 60 % tras el análisis contextual.">
          {items.length ? <div className="card px-4">{items.map((p) => <DiscardRow key={p.id} p={p} />)}</div> : <Empty>Sin descartes.</Empty>}
        </Section>
      ) : items.length ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{items.map((p, i) => (
          <div key={p.id} className="relative"><span className="absolute -left-1 -top-2 z-10 rounded-full bg-accent px-2 text-xs font-bold">#{i + 1}</span><PropCard p={p} /></div>
        ))}</div>
      ) : <Empty>No hay predicciones en esta categoría.</Empty>}
    </>
  );
}
