"use client";

import Link from "next/link";
import { useMemo } from "react";
import { ErrorBox, Loading, Section, TeamTag } from "@/components/ui";
import { dateTime, useApi } from "@/lib/api";

export default function Injuries() {
  const { data, error } = useApi<any>("/api/injuries");
  const byTeam = useMemo(() => {
    const m = new Map<string, any[]>();
    for (const i of data?.items ?? []) m.set(i.team.id, [...(m.get(i.team.id) ?? []), i]);
    return [...m.values()];
  }, [data]);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading what="lesiones" />;
  return (
    <Section title="Reporte de lesiones" subtitle={<>Fuente: <a className="text-accent hover:underline" href={data.source} target="_blank" rel="noreferrer">ESPN</a> · consultado {dateTime(data.fetched_at)} · referencia oficial: <a className="text-accent hover:underline" href={data.official_reference} target="_blank" rel="noreferrer">NBA</a>. Los jugadores Out, Doubtful o en duda (Day-To-Day/Questionable) se excluyen de las recomendaciones.</>}>
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {byTeam.map((list) => (
          <div key={list[0].team.id} className="card p-4">
            <div className="mb-2"><TeamTag team={list[0].team} /></div>
            <ul className="space-y-2">{list.map((i: any) => (
              <li key={i.player_id} className="text-sm">
                <div className="flex items-center justify-between gap-2">
                  <Link href={`/jugador/${i.player_id}`} className="font-medium hover:underline">{i.player_name}</Link>
                  <span className={`chip ${i.status === "Out" ? "border-critical/60 text-critical" : "border-warning/60 text-warning"}`}>{i.status === "Out" ? "■" : "▲"} {i.status}</span>
                </div>
                <p className="text-xs text-ink-2">{i.comment}</p>
                <p className="text-[11px] text-ink-3">Actualizado: {dateTime(i.reported_at)}</p>
              </li>))}</ul>
          </div>
        ))}
      </div>
    </Section>
  );
}
