"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import type { TeamRef } from "@/lib/api";

export function Section({ title, subtitle, children, right }: { title: string; subtitle?: ReactNode; children: ReactNode; right?: ReactNode }) {
  return (
    <section className="mb-8">
      <div className="mb-3 flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold">{title}</h2>
          {subtitle && <p className="text-sm text-ink-2">{subtitle}</p>}
        </div>
        {right}
      </div>
      {children}
    </section>
  );
}

export function Loading({ what = "datos" }: { what?: string }) {
  return <div className="card p-6 text-sm text-ink-2">Cargando {what}…</div>;
}

export function ErrorBox({ error }: { error: string }) {
  return (
    <div className="card border-critical/50 p-4 text-sm">
      <span className="font-semibold text-critical">⚠ Error:</span> {error}. Verifica que el backend esté en ejecución.
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="card p-6 text-sm text-ink-2">{children}</div>;
}

export function TeamTag({ team, size = 20 }: { team: TeamRef | null | undefined; size?: number }) {
  if (!team) return <span>—</span>;
  return (
    <Link href={`/equipos/${team.id}`} className="inline-flex items-center gap-1.5 hover:underline">
      {team.logo && <img src={team.logo} alt="" width={size} height={size} className="shrink-0" />}
      <span className="font-medium">{team.abbr ?? team.id}</span>
    </Link>
  );
}

const RISK: Record<string, { cls: string; icon: string }> = {
  Bajo: { cls: "text-good-text border-good/50", icon: "●" },
  Medio: { cls: "text-warning border-warning/50", icon: "▲" },
  Alto: { cls: "text-critical border-critical/60", icon: "■" },
};

export function RiskBadge({ level }: { level: string }) {
  const r = RISK[level];
  if (!r) return <span className="chip">Riesgo —</span>;
  return (
    <span className={`chip ${r.cls}`} title="Nivel de riesgo derivado de los escenarios simulados">
      <span aria-hidden>{r.icon}</span> Riesgo {level.toLowerCase()}
    </span>
  );
}

export function ResultBadge({ hit, voidReason, locked }: { hit: boolean | null; voidReason: string | null; locked: boolean }) {
  if (voidReason) return <span className="chip">Anulada · {voidReason}</span>;
  if (hit === true) return <span className="chip border-good/60 text-good-text">✓ Acertada</span>;
  if (hit === false) return <span className="chip border-critical/60 text-critical">✕ Fallada</span>;
  return <span className="chip">{locked ? "🔒 Bloqueada · en juego" : "Pendiente"}</span>;
}

export function Kpi({ label, value, hint }: { label: string; value: ReactNode; hint?: ReactNode }) {
  return (
    <div className="card p-4">
      <div className="text-xs uppercase tracking-wide text-ink-3">{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular">{value}</div>
      {hint && <div className="mt-1 text-xs text-ink-2">{hint}</div>}
    </div>
  );
}

export function Table({ head, rows, dense }: { head: ReactNode[]; rows: ReactNode[][]; dense?: boolean }) {
  return (
    <div className="card overflow-x-auto">
      <table className="w-full text-sm tabular">
        <thead>
          <tr className="border-b border-line text-left text-xs uppercase tracking-wide text-ink-3">
            {head.map((h, i) => <th key={i} className="px-3 py-2 font-medium">{h}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="border-b border-line/60 last:border-0 hover:bg-surface-2">
              {r.map((c, j) => <td key={j} className={`px-3 ${dense ? "py-1" : "py-2"} align-top`}>{c}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Disclaimer() {
  return (
    <p className="mt-10 border-t border-line pt-4 text-xs text-ink-3">
      Las probabilidades proceden de simulaciones estadísticas con datos reales y son estimaciones con incertidumbre:
      ningún resultado está garantizado. Esta aplicación no usa cuotas, momios ni líneas de casas de apuestas.
    </p>
  );
}
