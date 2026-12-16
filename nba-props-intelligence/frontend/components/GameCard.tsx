"use client";
import Link from "next/link";
import type { Game } from "@/lib/api";
import { timeET } from "@/lib/api";

const STATUS: Record<string, string> = {
  STATUS_SCHEDULED: "Programado", STATUS_IN_PROGRESS: "En juego", STATUS_HALFTIME: "Descanso", STATUS_END_PERIOD: "Fin de periodo",
  STATUS_FINAL: "Final", STATUS_POSTPONED: "Aplazado", STATUS_CANCELED: "Cancelado",
};

export function GameCard({ g }: { g: Game }) {
  const final = g.status === "STATUS_FINAL";
  return (
    <Link href={`/partido/${g.id}`} className="card block p-4 hover:border-accent/60">
      <div className="flex items-center justify-between text-xs text-ink-2">
        <span>{STATUS[g.status] ?? g.status}</span>
        <span>{final ? "" : timeET(g.start_time)}</span>
      </div>
      {[g.away, g.home].map((t, i) => (
        <div key={t.id} className="mt-2 flex items-center justify-between">
          <span className="flex items-center gap-2">
            {t.logo && <img src={t.logo} alt="" width={26} height={26} />}
            <span className="font-semibold">{t.name ?? t.abbr}</span>
            {i === 1 && <span className="text-xs text-ink-3">(local)</span>}
          </span>
          <span className="text-lg font-bold tabular">{final ? (i === 0 ? g.away_score : g.home_score) : ""}</span>
        </div>
      ))}
      <div className="mt-3 text-xs text-ink-2">{g.n_props ?? 0} predicciones publicadas · {g.venue ?? ""}</div>
    </Link>
  );
}
