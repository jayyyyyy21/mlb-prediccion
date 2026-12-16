"use client";

import { use, useState } from "react";
import { GameLogChart } from "@/components/charts";
import { PropCard } from "@/components/PropCard";
import { ErrorBox, Loading, Section, Table, TeamTag } from "@/components/ui";
import { num, useApi } from "@/lib/api";

const KEYS: [string, string][] = [["pts", "Puntos"], ["reb", "Rebotes"], ["ast", "Asistencias"], ["tpm", "Triples"], ["stl", "Robos"], ["blk", "Tapones"], ["oreb", "Reb. of."], ["dreb", "Reb. def."], ["min", "Minutos"]];

export default function PlayerPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data, error } = useApi<any>(`/api/players/${id}`);
  const [stat, setStat] = useState("pts");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading what="jugador" />;
  const pl = data.player;
  const log = data.game_log.filter((g: any) => !g.dnp).slice(0, 25).reverse().map((g: any) => ({ name: g.date.slice(5), value: g[stat] }));
  const pending = data.predictions.filter((p: any) => p.status === "published" && p.hit == null && !p.void_reason);
  return (
    <>
      <div className="card mb-6 flex flex-wrap items-center gap-4 p-5">
        {pl.headshot && <img src={pl.headshot} alt="" width={84} height={62} className="rounded-lg bg-surface-2" />}
        <div>
          <h1 className="text-2xl font-bold">{pl.name}</h1>
          <div className="mt-1 flex items-center gap-2 text-sm text-ink-2"><TeamTag team={pl.team} /> · {pl.position} · <a href={pl.link} target="_blank" rel="noreferrer" className="text-accent hover:underline">ESPN</a></div>
          {data.injury && <div className="mt-2 text-sm"><span className="font-semibold text-critical">■ {data.injury.status}</span> <span className="text-ink-2">{data.injury.comment}</span></div>}
        </div>
      </div>
      <Section title="Resumen estadístico">
        <Table head={["", "Temporada", "Últ. 5", "Últ. 10", "Últ. 20", "Mediana", "Desv.", "Local", "Visit."]} dense
          rows={KEYS.map(([k, l]) => { const s = data.summary[k] ?? {}; return [l, num(s.season), num(s.l5), num(s.l10), num(s.l20), num(s.median), num(s.sd), num(s.home), num(s.away)]; })} />
      </Section>
      <Section title="Últimos partidos" right={
        <select value={stat} onChange={(e) => setStat(e.target.value)} aria-label="Estadística">{KEYS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>}>
        <div className="card p-3"><GameLogChart data={log} label={KEYS.find((k) => k[0] === stat)?.[1] ?? stat} /></div>
      </Section>
      {pending.length > 0 && <Section title="Predicciones vigentes"><div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{pending.map((p: any) => <PropCard key={p.id} p={p} compact />)}</div></Section>}
      <Section title="Registro de partidos">
        <Table dense head={["Fecha", "Rival", "Min", "PTS", "REB", "AST", "3PM", "STL", "BLK", "TC", "TL", "PF", "+/-"]}
          rows={data.game_log.map((g: any) => g.dnp
            ? [g.date, `${g.home ? "vs" : "@"} ${g.opp}`, <span key="d" className="text-ink-3">No jugó{g.dnp_reason ? ` (${g.dnp_reason})` : ""}</span>, "", "", "", "", "", "", "", "", "", ""]
            : [g.date, `${g.home ? "vs" : "@"} ${g.opp}`, g.min, g.pts, g.reb, g.ast, `${g.tpm}/${g.tpa}`, g.stl, g.blk, `${g.fgm}/${g.fga}`, `${g.ftm}/${g.fta}`, g.pf, g.pm])} />
      </Section>
    </>
  );
}
