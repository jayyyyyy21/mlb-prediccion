"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { Empty, ErrorBox, Loading, Section, TeamTag } from "@/components/ui";
import { useApi } from "@/lib/api";

function Results() {
  const q = useSearchParams().get("q") ?? "";
  const { data, error } = useApi<any>(q ? `/api/players/search?q=${encodeURIComponent(q)}` : null);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading what="resultados" />;
  return (
    <Section title={`Resultados para «${q}»`}>
      {data.items.length ? (
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">{data.items.map((p: any) => (
          <Link key={p.id} href={`/jugador/${p.id}`} className="card flex items-center gap-3 p-3 hover:border-accent/60">
            {p.headshot && <img src={p.headshot} alt="" width={48} height={35} />}
            <div><div className="font-medium">{p.name}</div><div className="text-xs text-ink-2"><TeamTag team={p.team} size={14} /> · {p.position}</div></div>
          </Link>))}</div>
      ) : <Empty>No se encontraron jugadores.</Empty>}
    </Section>
  );
}

export default function Search() {
  return <Suspense fallback={<Loading />}><Results /></Suspense>;
}
