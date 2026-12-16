"use client";

import { useState } from "react";
import { DatePick } from "@/components/DatePick";
import { DiscardRow } from "@/components/PropCard";
import { Empty, ErrorBox, Loading, Section, Table } from "@/components/ui";
import { type Pred, dateTime, pct, todayET, useApi } from "@/lib/api";

export default function Risks() {
  const [day, setDay] = useState(todayET());
  const disc = useApi<{ items: Pred[] }>(`/api/predictions?date=${day}&status=discarded&dedupe=false&limit=2000`);
  const ch = useApi<any>(`/api/changes?date=${day}`);
  const pub = useApi<{ items: Pred[] }>(`/api/predictions?date=${day}&sort=risk&limit=2000`);
  const players = (disc.data?.items ?? []).filter((p) => p.stat === "*");
  const props = (disc.data?.items ?? []).filter((p) => p.stat !== "*");
  const risky = (pub.data?.items ?? []).filter((p) => p.risk_level !== "Bajo").reverse().slice(0, 20);
  return (
    <>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold">Riesgos, descartes y cambios</h1>
        <DatePick value={day} onChange={setDay} />
      </div>
      {disc.error && <ErrorBox error={disc.error} />}
      <Section title={`Jugadores descartados (${players.length})`} subtitle="Lesión, falta de muestra o minutos insuficientes.">
        {!disc.data ? <Loading /> : players.length ? <div className="card px-4">{players.map((p) => <DiscardRow key={p.id} p={p} />)}</div> : <Empty>Ninguno.</Empty>}
      </Section>
      <Section title={`Props descartados tras el análisis contextual (${props.length})`} subtitle="Superaban el 60 % sin contexto y bajan del mínimo al considerar rival, ritmo, descanso, forma o bajas.">
        {!disc.data ? <Loading /> : props.length ? <div className="card px-4">{props.map((p) => <DiscardRow key={p.id} p={p} />)}</div> : <Empty>Ninguno.</Empty>}
      </Section>
      <Section title="Props publicados con mayor riesgo contextual">
        {risky.length ? <Table dense head={["Jugador", "Prop", "Prob.", "Riesgo", "Principales riesgos"]} rows={risky.map((p) => [
          p.player_name, p.label, pct(p.probability), p.risk_level, (p.risks ?? []).slice(0, 3).map((r) => `${r.label}${r.impact_pp ? ` (${r.impact_pp} pp)` : ""}`).join(" · ")])} />
          : <Empty>Sin props de riesgo medio o alto.</Empty>}
      </Section>
      <Section title="Historial de cambios" subtitle="Recalculos por nuevos reportes de lesiones, alineaciones o datos, con hora y motivo.">
        {ch.data?.items?.length ? <Table dense head={["Hora", "Jugador", "Prop", "Antes", "Después", "Motivo"]} rows={ch.data.items.map((c: any) => [
          dateTime(c.changed_at), c.player_name, c.stat === "*" ? "Jugador" : `${c.threshold}+ ${c.stat_label}`,
          `${pct(c.old_probability)} ${c.old_status ?? ""}`, `${pct(c.new_probability)} ${c.new_status ?? ""}`, c.reason])} /> : <Empty>Sin cambios registrados en esta fecha.</Empty>}
      </Section>
    </>
  );
}
