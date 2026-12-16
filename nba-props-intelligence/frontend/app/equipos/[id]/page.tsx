"use client";

import { use } from "react";
import { ProfileChart } from "@/components/charts";
import { ErrorBox, Loading, Section, Table, TeamTag } from "@/components/ui";
import { num, useApi } from "@/lib/api";

export default function TeamPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data, error } = useApi<any>(`/api/teams/${id}`);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading what="equipo" />;
  const o = data.overview ?? {};
  const name = data.team?.abbr ?? "Equipo";
  const pctf = (v: number) => `${Math.round(v * 100)}%`;
  const ppsf = (v: number) => v.toFixed(2);
  const tbl = (rows: any[]) => rows.map((r) => [r.label, `${num(r.freq * 100)} %`, `${num(r.league_freq * 100)} %`, r.pps.toFixed(2), r.league_pps.toFixed(2), r.attempts]);
  return (
    <>
      <div className="mb-6 flex items-center gap-3 text-2xl font-bold"><TeamTag team={data.team} size={40} /> <span>{data.team?.name}</span></div>
      <div className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-5">
        {[["Ritmo", num(o.pace)], ["Ofensiva", num(o.ortg)], ["Defensa", num(o.drtg)], ["Neto", num(o.net)], ["Partidos", o.games]].map(([l, v]) => (
          <div key={l as string} className="card p-3"><div className="text-xs text-ink-3">{l}</div><div className="text-xl font-semibold tabular">{v}</div></div>))}
      </div>
      <p className="mb-6 text-sm text-ink-2">{data.note}</p>
      <div className="grid gap-6 xl:grid-cols-2">
        <Section title="Ataque: eficiencia por tipo de tiro" subtitle="Puntos por tiro frente a la media de la liga">
          <div className="card p-3"><ProfileChart data={data.offense} valueKey="pps" leagueKey="league_pps" teamName={name} fmt={ppsf} /></div>
          <div className="mt-3"><Table dense head={["Categoría", "Frec.", "Frec. liga", "PPT", "PPT liga", "Intentos"]} rows={tbl(data.offense)} /></div>
        </Section>
        <Section title="Defensa: lo que permite por tipo de tiro" subtitle="Puntos por tiro concedidos frente a la media de la liga (más alto = peor defensa)">
          <div className="card p-3"><ProfileChart data={data.defense} valueKey="pps" leagueKey="league_pps" teamName={`${name} (concede)`} fmt={ppsf} /></div>
          <div className="mt-3"><Table dense head={["Categoría", "Frec.", "Frec. liga", "PPT", "PPT liga", "Intentos"]} rows={tbl(data.defense)} /></div>
        </Section>
      </div>
      <Section title="Frecuencia de tiro del ataque">
        <div className="card p-3"><ProfileChart data={data.offense} valueKey="freq" leagueKey="league_freq" teamName={name} fmt={pctf} /></div>
      </Section>
    </>
  );
}
