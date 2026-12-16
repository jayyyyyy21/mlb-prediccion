"use client";

import { use, useMemo } from "react";
import { DiscardRow, PropCard } from "@/components/PropCard";
import { Empty, ErrorBox, Loading, Section, Table, TeamTag } from "@/components/ui";
import { type Game, type Pred, num, timeET, useApi } from "@/lib/api";

export default function GamePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data, error } = useApi<{ game: Game; predictions: Pred[]; team_profiles: Record<string, any> }>(`/api/games/${id}`);
  const groups = useMemo(() => {
    const pub = (data?.predictions ?? []).filter((p) => p.status === "published");
    const m = new Map<string, Pred[]>();
    for (const p of pub) m.set(p.player_id, [...(m.get(p.player_id) ?? []), p]);
    return [...m.values()].map((ps) => ps.sort((a, b) => b.probability - a.probability)).sort((a, b) => b[0].probability - a[0].probability);
  }, [data]);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading what="partido" />;
  const g = data.game;
  const disc = data.predictions.filter((p) => p.status === "discarded");
  const prof = (tid: string) => data.team_profiles[tid]?.overview;
  const rows: [string, string, (o: any) => string][] = [
    ["Ritmo (posesiones/48)", "pace", (o) => num(o?.pace)], ["Rating ofensivo", "ortg", (o) => num(o?.ortg)],
    ["Rating defensivo", "drtg", (o) => num(o?.drtg)], ["Neto", "net", (o) => num(o?.net)],
    ["% de tiros que son triples", "three_rate", (o) => num((o?.three_rate ?? 0) * 100)],
    ["Triples rivales permitidos (%)", "opp_three_rate", (o) => num((o?.opp_three_rate ?? 0) * 100)],
    ["% rebote ofensivo", "oreb_pct", (o) => num((o?.oreb_pct ?? 0) * 100)], ["% rebote defensivo", "dreb_pct", (o) => num((o?.dreb_pct ?? 0) * 100)],
    ["Pérdidas por posesión (%)", "tov_pct", (o) => num((o?.tov_pct ?? 0) * 100)], ["Pérdidas forzadas (%)", "forced_tov_pct", (o) => num((o?.forced_tov_pct ?? 0) * 100)],
  ];
  return (
    <>
      <div className="card mb-6 flex flex-wrap items-center justify-between gap-4 p-5">
        <div className="flex items-center gap-4 text-xl font-bold">
          <TeamTag team={g.away} size={36} /> <span className="text-ink-3">@</span> <TeamTag team={g.home} size={36} />
        </div>
        <div className="text-right text-sm text-ink-2">
          <div>{g.date} · {timeET(g.start_time)}</div><div>{g.venue}</div>
          <a href={g.link} target="_blank" rel="noreferrer" className="text-accent hover:underline">Ficha en ESPN</a>
        </div>
      </div>
      <Section title="Cruce de estilos" subtitle="Temporada actual, calculado a partir de boxscores.">
        <Table head={["", g.away.abbr, g.home.abbr]} dense rows={rows.map(([l, , f]) => [l, f(prof(g.away.id)), f(prof(g.home.id))])} />
      </Section>
      <Section title="Predicciones por jugador">
        {groups.length ? (
          <div className="space-y-6">{groups.map((ps) => (
            <div key={ps[0].player_id}>
              <h3 className="mb-2 font-semibold">{ps[0].player_name} <span className="text-sm font-normal text-ink-3">· {ps[0].team.abbr} · {num(ps[0].projected_minutes, 0)} min previstos</span></h3>
              <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{ps.map((p) => <PropCard key={p.id} p={p} compact />)}</div>
            </div>
          ))}</div>
        ) : <Empty>No hay predicciones publicadas para este partido.</Empty>}
      </Section>
      {disc.length > 0 && <Section title="Descartes del partido"><div className="card px-4">{disc.map((p) => <DiscardRow key={p.id} p={p} />)}</div></Section>}
    </>
  );
}
