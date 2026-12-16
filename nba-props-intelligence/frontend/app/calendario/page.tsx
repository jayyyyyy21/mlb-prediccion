"use client";

import Link from "next/link";
import { ErrorBox, Loading, Section, TeamTag } from "@/components/ui";
import { type Game, timeET, useApi } from "@/lib/api";

export default function Calendar() {
  const { data, error } = useApi<{ days: Record<string, Game[]>; note: string }>("/api/schedule?days=14");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading what="calendario" />;
  return (
    <Section title="Calendario de partidos" subtitle={data.note}>
      <div className="space-y-6">
        {Object.entries(data.days).map(([d, gs]) => (
          <div key={d}>
            <h3 className="mb-2 font-semibold">{new Date(d + "T12:00:00").toLocaleDateString("es-MX", { weekday: "long", day: "numeric", month: "long" })}</h3>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">{gs.map((g) => (
              <Link key={g.id} href={`/partido/${g.id}`} className="card flex items-center justify-between p-3 text-sm hover:border-accent/60">
                <span className="flex items-center gap-2"><TeamTag team={g.away} size={18} /> @ <TeamTag team={g.home} size={18} /></span>
                <span className="text-ink-2 tabular">{g.status === "STATUS_FINAL" ? `${g.away_score}-${g.home_score}` : timeET(g.start_time)}</span>
              </Link>))}</div>
          </div>
        ))}
      </div>
    </Section>
  );
}
