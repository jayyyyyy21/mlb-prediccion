"use client";

import Link from "next/link";
import { useState } from "react";
import { DatePick } from "@/components/DatePick";
import { GameCard } from "@/components/GameCard";
import { PropCard } from "@/components/PropCard";
import { Empty, ErrorBox, Kpi, Loading, Section } from "@/components/ui";
import { type Game, type Pred, dateTime, todayET, useApi } from "@/lib/api";

export default function Home() {
  const [day, setDay] = useState(todayET());
  const games = useApi<{ games: Game[] }>(`/api/games?date=${day}`);
  const rk = useApi<any>(`/api/rankings?date=${day}`);
  const st = useApi<any>(`/api/status`);
  const cnt = useApi<{ count: number }>(`/api/predictions?date=${day}&dedupe=false&limit=1`);
  const top: Pred[] = rk.data?.top_general ?? [];
  const low: Pred[] = rk.data?.low_risk ?? [];
  const disc: Pred[] = rk.data?.discarded ?? [];
  return (
    <>
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Jornada NBA</h1>
          <p className="text-sm text-ink-2">
            Datos actualizados: boxscores hasta {dateTime(st.data?.data?.last_game)} · lesiones {dateTime(st.data?.data?.injuries_fetched_at)}
          </p>
        </div>
        <DatePick value={day} onChange={setDay} />
      </div>

      <div className="mb-8 grid grid-cols-2 gap-3 md:grid-cols-4">
        <Kpi label="Partidos" value={games.data?.games.length ?? "—"} />
        <Kpi label="Props publicados" value={cnt.data?.count ?? "—"} hint="≥ 60 % tras análisis de contexto" />
        <Kpi label="Descartes" value={disc.length} hint="Jugadores y props con motivo" />
        <Kpi label="Simulaciones" value={st.data?.settings?.n_sims?.toLocaleString("es-MX") ?? "—"} hint="por jugador y partido" />
      </div>

      <Section title="Partidos" subtitle="Hora del Este (ET)">
        {games.error ? <ErrorBox error={games.error} /> : games.loading && !games.data ? <Loading what="partidos" /> :
          games.data?.games.length ? (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{games.data.games.map((g) => <GameCard key={g.id} g={g} />)}</div>
          ) : <Empty>No hay partidos para esta fecha.</Empty>}
      </Section>

      <Section title="Top 10 de la jornada" subtitle="Ordenados por probabilidad, como máximo 2 props por jugador para no saturar."
        right={<Link href="/rankings" className="text-sm text-accent hover:underline">Ver todos los rankings →</Link>}>
        {rk.error ? <ErrorBox error={rk.error} /> : !rk.data ? <Loading what="predicciones" /> : top.length ? (
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{top.map((p) => <PropCard key={p.id} p={p} />)}</div>
        ) : <Empty>No hay predicciones publicadas para esta fecha. Si hay partidos, ejecuta la actualización de la jornada en el backend.</Empty>}
      </Section>

      {low.length > 0 && (
        <Section title="Menor riesgo contextual" subtitle="Props cuyo nivel de riesgo simulado es bajo.">
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{low.slice(0, 6).map((p) => <PropCard key={p.id} p={p} compact />)}</div>
        </Section>
      )}
    </>
  );
}

