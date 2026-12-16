"use client";

import Link from "next/link";
import type { Pred } from "@/lib/api";
import { num, pct, tierColor } from "@/lib/api";
import { ResultBadge, RiskBadge, TeamTag } from "./ui";

export function PropCard({ p, compact = false }: { p: Pred; compact?: boolean }) {
  const risks = (p.risks || []).filter((r) => r.kind !== "aviso" || !compact).slice(0, compact ? 2 : 4);
  const fav = (p.favorable || []).slice(0, compact ? 2 : 3);
  return (
    <article className="card flex flex-col p-4">
      <div className="flex items-center justify-between gap-2 text-xs text-ink-2">
        <span className="flex items-center gap-1.5">
          <TeamTag team={p.team} size={16} /> <span>{p.home ? "vs" : "@"}</span> <TeamTag team={p.opponent} size={16} />
        </span>
        <ResultBadge hit={p.hit} voidReason={p.void_reason} locked={p.locked} />
      </div>
      <Link href={`/jugador/${p.player_id}`} className="mt-2 text-base font-semibold hover:underline">{p.player_name}</Link>
      <div className="mt-1 flex items-end justify-between gap-3">
        <Link href={`/prediccion/${p.id}`} className="text-xl font-bold leading-tight hover:underline">{p.label}</Link>
        <div className="text-right">
          <div className={`text-3xl font-bold tabular ${tierColor(p.probability)}`}>{pct(p.probability, 0)}</div>
          <div className="text-xs text-ink-2">Probabilidad {p.tier.toLowerCase()}</div>
        </div>
      </div>
      <div className="mt-3 grid grid-cols-3 gap-2 text-center">
        <Stat label="Proyección" value={num(p.projection, 1)} />
        <Stat label="Últimos 10" value={p.hit_rate_l10 ?? "—"} />
        <Stat label="Minutos prev." value={num(p.projected_minutes, 0)} />
      </div>
      {!compact && (
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <FactorList title="Factores favorables" items={fav.map((f) => f.label + (f.impact_pp ? ` (${f.impact_pp > 0 ? "+" : ""}${f.impact_pp} pp)` : ""))} tone="good" />
          <FactorList title="Factores de riesgo" items={risks.map((r) => r.label + (r.impact_pp ? ` (${r.impact_pp} pp)` : ""))} tone="risk" />
        </div>
      )}
      {compact && risks.length > 0 && (
        <p className="mt-3 text-xs text-ink-2"><span className="text-serious">▲ Riesgo:</span> {risks.map((r) => r.label).join(" · ")}</p>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <RiskBadge level={p.risk_level} />
        <span className="chip" title="Calidad de los datos (independiente de la probabilidad)">Datos {p.data_quality_label?.toLowerCase() ?? ""} · {num(p.data_quality, 0)}/100</span>
        {p.calibrated === false && <span className="chip" title="Aún no hay suficiente backtest para calibrar esta estadística">Sin calibrar</span>}
        <span className="chip text-good-text border-good/40">Disponible</span>
      </div>
    </article>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg bg-surface-2 px-2 py-2">
      <div className="text-[11px] uppercase tracking-wide text-ink-3">{label}</div>
      <div className="text-lg font-semibold tabular">{value}</div>
    </div>
  );
}

function FactorList({ title, items, tone }: { title: string; items: string[]; tone: "good" | "risk" }) {
  return (
    <div>
      <div className={`mb-1 text-xs font-semibold ${tone === "good" ? "text-good-text" : "text-serious"}`}>
        {tone === "good" ? "● " : "▲ "}{title}
      </div>
      {items.length ? (
        <ul className="space-y-0.5 text-xs text-ink-2">{items.map((t, i) => <li key={i}>• {t}</li>)}</ul>
      ) : (
        <p className="text-xs text-ink-3">{tone === "good" ? "Sin factores destacados" : "Sin riesgos relevantes detectados"}</p>
      )}
    </div>
  );
}

export function DiscardRow({ p }: { p: Pred }) {
  return (
    <div className="flex flex-col gap-1 border-b border-line/60 py-2 last:border-0 sm:flex-row sm:items-start sm:gap-4">
      <div className="min-w-48">
        <Link href={`/jugador/${p.player_id}`} className="font-medium hover:underline">{p.player_name}</Link>
        <div className="text-xs text-ink-3"><TeamTag team={p.team} size={14} /> {p.stat !== "*" ? `· ${p.label}` : ""}</div>
      </div>
      <p className="text-sm text-ink-2">{p.discard_reason}</p>
    </div>
  );
}
