"use client";

import { useState } from "react";
import { ErrorBox, Loading, Section, Table, TeamTag } from "@/components/ui";
import { num, useApi } from "@/lib/api";

const COLS: [string, string, (v: number) => string][] = [
  ["net", "Neto", (v) => num(v)], ["ortg", "Of. rtg", (v) => num(v)], ["drtg", "Def. rtg", (v) => num(v)], ["pace", "Ritmo", (v) => num(v)],
  ["three_rate", "% triples", (v) => num(v * 100)], ["ft_rate", "TL/TC", (v) => num(v * 100)], ["oreb_pct", "% reb. of.", (v) => num(v * 100)],
  ["dreb_pct", "% reb. def.", (v) => num(v * 100)], ["tov_pct", "% pérdidas", (v) => num(v * 100)], ["forced_tov_pct", "% pérd. forzadas", (v) => num(v * 100)],
  ["ast_rate", "% asistidas", (v) => num(v * 100)], ["opp_three_rate", "% triples rival", (v) => num(v * 100)],
  ["blk_per_game", "Tapones/p", (v) => num(v)], ["stl_per_game", "Robos/p", (v) => num(v)],
];

export default function Teams() {
  const { data, error } = useApi<any>("/api/teams");
  const [sort, setSort] = useState("net");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading what="equipos" />;
  const items = [...data.items].sort((a, b) => (sort === "drtg" || sort === "tov_pct" ? a[sort] - b[sort] : b[sort] - a[sort]));
  return (
    <Section title={`Análisis por equipo · temporada ${data.season - 1}-${String(data.season).slice(2)}`}
      subtitle="Ritmo y eficiencia por 100 posesiones estimadas desde boxscores. Pulsa una columna para ordenar; pulsa un equipo para ver su estilo de juego.">
      <Table head={["Equipo", "PJ", ...COLS.map(([k, l]) => (
        <button key={k} onClick={() => setSort(k)} className={sort === k ? "text-accent" : "hover:text-ink"}>{l}</button>))]}
        rows={items.map((t) => [<TeamTag key="t" team={t.team} />, t.games, ...COLS.map(([k, , f]) => f(t[k]))])} dense />
    </Section>
  );
}
