"use client";

import { useMemo, useState } from "react";
import { DatePick } from "@/components/DatePick";
import { PropCard } from "@/components/PropCard";
import { Empty, ErrorBox, Loading, Section } from "@/components/ui";
import { type Game, type Pred, STATS, todayET, useApi } from "@/lib/api";

const SORTS = [
  ["probability", "Probabilidad"], ["consistency", "Consistencia"], ["quality", "Calidad de datos"],
  ["relevance", "Relevancia estadística"], ["risk", "Menor riesgo"],
];

export default function PropsPage() {
  const [day, setDay] = useState(todayET());
  const [f, setF] = useState({
    min_prob: "60", max_prob: "99", player: "", team: "", game: "", stat: "", min_threshold: "", max_threshold: "",
    venue: "", risk: "", min_minutes: "", min_quality: "", min_consistency: "", sort: "probability", dedupe: "true", dedupe_by: "threshold",
  });
  const set = (k: string, v: string) => setF((x) => ({ ...x, [k]: v }));
  const games = useApi<{ games: Game[] }>(`/api/games?date=${day}`);
  const qs = useMemo(() => {
    const p = new URLSearchParams({ date: day });
    p.set("min_prob", String(Number(f.min_prob || 0) / 100));
    p.set("max_prob", String(Number(f.max_prob || 100) / 100));
    for (const k of ["player", "team", "game", "stat", "min_threshold", "max_threshold", "venue", "risk", "min_minutes", "min_quality", "sort", "dedupe", "dedupe_by"] as const)
      if ((f as any)[k]) p.set(k, (f as any)[k]);
    if (f.min_consistency) p.set("min_consistency", String(Number(f.min_consistency) / 100));
    return p.toString();
  }, [day, f]);
  const res = useApi<{ count: number; items: Pred[] }>(`/api/predictions?${qs}`);
  const teams = useMemo(() => {
    const m = new Map<string, string>();
    games.data?.games.forEach((g) => { m.set(g.home.id, g.home.abbr ?? g.home.id); m.set(g.away.id, g.away.abbr ?? g.away.id); });
    return [...m.entries()];
  }, [games.data]);

  return (
    <>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold">Explorador de props</h1>
        <DatePick value={day} onChange={setDay} />
      </div>
      <div className="card mb-6 grid grid-cols-2 gap-3 p-4 text-sm md:grid-cols-4 lg:grid-cols-6">
        <Field label="Prob. mínima (%)"><input type="number" min={60} max={99} value={f.min_prob} onChange={(e) => set("min_prob", e.target.value)} /></Field>
        <Field label="Prob. máxima (%)"><input type="number" min={60} max={99} value={f.max_prob} onChange={(e) => set("max_prob", e.target.value)} /></Field>
        <Field label="Jugador"><input value={f.player} onChange={(e) => set("player", e.target.value)} placeholder="Nombre" /></Field>
        <Field label="Equipo">
          <select value={f.team} onChange={(e) => set("team", e.target.value)}>
            <option value="">Todos</option>{teams.map(([id, a]) => <option key={id} value={id}>{a}</option>)}
          </select>
        </Field>
        <Field label="Partido">
          <select value={f.game} onChange={(e) => set("game", e.target.value)}>
            <option value="">Todos</option>
            {games.data?.games.map((g) => <option key={g.id} value={g.id}>{g.away.abbr} @ {g.home.abbr}</option>)}
          </select>
        </Field>
        <Field label="Estadística">
          <select value={f.stat} onChange={(e) => set("stat", e.target.value)}>
            <option value="">Todas</option>{STATS.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
          </select>
        </Field>
        <Field label="Umbral mín."><input type="number" value={f.min_threshold} onChange={(e) => set("min_threshold", e.target.value)} /></Field>
        <Field label="Umbral máx."><input type="number" value={f.max_threshold} onChange={(e) => set("max_threshold", e.target.value)} /></Field>
        <Field label="Local / visitante">
          <select value={f.venue} onChange={(e) => set("venue", e.target.value)}>
            <option value="">Ambos</option><option value="home">Local</option><option value="away">Visitante</option>
          </select>
        </Field>
        <Field label="Riesgo">
          <select value={f.risk} onChange={(e) => set("risk", e.target.value)}>
            <option value="">Todos</option><option value="Bajo">Bajo</option><option value="Bajo,Medio">Bajo y medio</option><option value="Alto">Alto</option>
          </select>
        </Field>
        <Field label="Minutos prev. mín."><input type="number" value={f.min_minutes} onChange={(e) => set("min_minutes", e.target.value)} /></Field>
        <Field label="Calidad datos mín. (0-100)"><input type="number" value={f.min_quality} onChange={(e) => set("min_quality", e.target.value)} /></Field>
        <Field label="Consistencia mín. (%)"><input type="number" value={f.min_consistency} onChange={(e) => set("min_consistency", e.target.value)} /></Field>
        <Field label="Ordenar por">
          <select value={f.sort} onChange={(e) => set("sort", e.target.value)}>{SORTS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
        </Field>
        <Field label="Umbrales por jugador">
          <select value={f.dedupe === "false" ? "all" : f.dedupe_by} onChange={(e) => {
            if (e.target.value === "all") set("dedupe", "false"); else { set("dedupe", "true"); set("dedupe_by", e.target.value); } }}>
            <option value="threshold">Uno: el más exigente</option><option value="probability">Uno: el más probable</option><option value="all">Todos</option>
          </select>
        </Field>
      </div>
      <Section title={res.data ? `${res.data.count} predicciones` : "Predicciones"} subtitle="Mostrar un único umbral por jugador y estadística evita saturar el listado con umbrales casi idénticos.">
        {res.error ? <ErrorBox error={res.error} /> : !res.data ? <Loading what="predicciones" /> : res.data.items.length ? (
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{res.data.items.map((p) => <PropCard key={p.id} p={p} />)}</div>
        ) : <Empty>Ninguna predicción cumple estos filtros.</Empty>}
      </Section>
    </>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="flex flex-col gap-1"><span className="text-xs text-ink-3">{label}</span>{children}</label>;
}
