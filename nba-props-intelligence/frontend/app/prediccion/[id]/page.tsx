"use client";

import Link from "next/link";
import { use } from "react";
import { DistributionChart, GameLogChart, LadderChart } from "@/components/charts";
import { ErrorBox, Loading, ResultBadge, RiskBadge, Section, Table, TeamTag } from "@/components/ui";
import { type Factor, type Pred, dateTime, num, pct, tierColor, useApi } from "@/lib/api";

export default function PredictionPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data: p, error } = useApi<Pred>(`/api/predictions/${id}`);
  const pl = useApi<any>(p ? `/api/players/${p.player_id}` : null);
  if (error) return <ErrorBox error={error} />;
  if (!p) return <Loading what="predicción" />;
  const prop = p.details?.prop ?? {};
  const player = p.details?.player ?? {};
  const h = prop.history ?? {};
  const statKey = p.stat;
  const log = (pl.data?.game_log ?? []).filter((g: any) => !g.dnp).slice(0, 20).reverse()
    .map((g: any) => ({ name: g.date.slice(5), value: statOf(g, statKey) }));
  return (
    <>
      <div className="mb-2 text-sm text-ink-2">
        <Link href={`/partido/${p.game_id}`} className="hover:underline">{p.team.abbr} {p.home ? "vs" : "@"} {p.opponent.abbr}</Link> · {p.date}
      </div>
      <div className="card mb-6 flex flex-wrap items-start justify-between gap-4 p-5">
        <div>
          <Link href={`/jugador/${p.player_id}`} className="text-2xl font-bold hover:underline">{p.player_name}</Link>
          <div className="mt-1 flex items-center gap-2 text-sm text-ink-2"><TeamTag team={p.team} /> · {player.position ?? ""}</div>
          <div className="mt-3 text-3xl font-bold">{p.label}</div>
          <div className="mt-3 flex flex-wrap gap-2">
            <RiskBadge level={p.risk_level} />
            <span className="chip">Datos {num(p.data_quality, 0)}/100</span>
            <span className="chip">{p.n_sims.toLocaleString("es-MX")} simulaciones</span>
            <span className="chip">Versión {p.version}</span>
            <ResultBadge hit={p.hit} voidReason={p.void_reason} locked={p.locked} />
          </div>
        </div>
        <div className="text-right">
          <div className={`text-5xl font-bold tabular ${tierColor(p.probability)}`}>{pct(p.probability)}</div>
          <div className="text-sm text-ink-2">Probabilidad {p.tier.toLowerCase()}</div>
          <div className="mt-2 text-xs text-ink-3">
            Sin contexto: {pct(prop.probability_without_context)} · Bruta simulada: {pct(prop.probability_raw)}
            {prop.calibrated ? " · calibrada" : " · sin calibrar"}
          </div>
          {prop.probability_if_uncertain_out != null && (
            <div className="text-xs text-ink-3">Si los compañeros en duda no juegan: {pct(prop.probability_if_uncertain_out)}</div>
          )}
          {p.actual != null && <div className="mt-2 text-sm">Resultado real: <b>{p.actual}</b></div>}
        </div>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Section title="Distribución simulada" subtitle={`Media ${num(prop.projection, 1)} · mediana ${prop.median} · P10–P90: ${prop.percentiles?.p10}–${prop.percentiles?.p90}`}>
          <div className="card p-3">{prop.distribution && <DistributionChart data={prop.distribution} threshold={p.threshold} />}</div>
        </Section>
        <Section title="Probabilidad por umbral" subtitle="Calculada sobre la misma simulación; la línea roja marca el mínimo publicable.">
          <div className="card p-3">{prop.ladder && <LadderChart data={prop.ladder} threshold={p.threshold} />}</div>
        </Section>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <FactorBox title="Factores favorables" items={prop.favorable ?? []} tone="good" />
        <FactorBox title="Factores de riesgo (por qué podría fallar)" items={prop.risks ?? []} tone="risk" />
      </div>

      <Section title="Rendimiento histórico" subtitle="La frecuencia histórica es contexto; no equivale a la probabilidad futura.">
        <div className="grid gap-4 lg:grid-cols-2">
          <Table head={["Ventana", "Promedio", "Cumple umbral"]} rows={[
            ["Temporada", num(h.season_avg, 1), String(prop.hits?.season ?? "—")],
            ["Últimos 3", num(h.l3, 1), "—"], ["Últimos 5", num(h.l5, 1), String(prop.hits?.l5 ?? "—")],
            ["Últimos 10", num(h.l10, 1), String(prop.hits?.l10 ?? "—")], ["Últimos 15", num(h.l15, 1), "—"],
            ["Últimos 20", num(h.l20, 1), String(prop.hits?.l20 ?? "—")],
            ["Mediana (20)", num(h.median_l20, 1), ""], ["Desv. estándar (20)", num(h.sd_l20, 2), ""],
            ["Coef. variación (15)", num(h.cv_l15, 2), ""], ["Tendencia (pendiente, 10)", num(h.trend_l10, 2), ""],
            ["Local / visitante", `${num(h.home_avg, 1)} / ${num(h.away_avg, 1)}`, ""],
          ]} dense />
          <div className="card p-3">
            <div className="mb-1 text-xs text-ink-3">Últimos 20 partidos frente al umbral</div>
            <GameLogChart data={log} threshold={p.threshold} label={p.stat_label} />
          </div>
        </div>
      </Section>

      <Section title="Minutos y participación">
        <Table head={["Indicador", "Valor"]} dense rows={[
          ["Minutos proyectados (media)", num(player.projected_minutes, 1)],
          ["Rango de minutos simulado (P10–P90)", (player.minutes_p10_p90 ?? []).join(" – ")],
          ["Minutos: últimos 5 / 10 / temporada", `${num(player.minutes_history?.l5)} / ${num(player.minutes_history?.l10)} / ${num(player.minutes_history?.season)}`],
          ["Titular en partidos recientes", pct(player.minutes_history?.starter_share_recent, 0)],
          ["Margen esperado del partido (equipo)", num(player.expected_margin, 1)],
          ["Tiros de campo / 36 (últ. 10)", num(player.usage_proxy?.fga_per36)], ["Tiros libres / 36", num(player.usage_proxy?.fta_per36)],
          ["Triples intentados / 36", num(player.usage_proxy?.tpa_per36)], ["Pérdidas / 36", num(player.usage_proxy?.tov_per36)],
          ["Canastas asistidas", pct(player.assisted_share, 0)],
          ["Compañeros de baja", (player.absent_teammates ?? []).join(", ") || "—"],
          ["Compañeros en duda", (player.uncertain_teammates ?? []).join(", ") || "—"],
        ]} />
        <p className="mt-2 text-xs text-ink-3">{player.usage_proxy?.note}</p>
      </Section>

      <Section title="Historial de versiones y cambios">
        <Table head={["Versión", "Probabilidad", "Estado", "Emitida"]} dense rows={(p.versions ?? []).map((v: any) => [
          `v${v.version}${v.superseded ? "" : " (vigente)"}`, pct(v.probability), v.status, dateTime(v.created_at)])} />
        {(p.changes ?? []).length > 0 && <div className="mt-3 space-y-1 text-sm text-ink-2">{p.changes!.map((c, i) => (
          <p key={i}>{dateTime(c.changed_at)}: {pct(c.old_probability)} → {pct(c.new_probability)} — {c.reason}</p>))}</div>}
        <p className="mt-2 text-xs text-ink-3">Las predicciones se guardan antes del partido y quedan bloqueadas al inicio; no se modifican retroactivamente. Huella SHA-256: <code className="break-all">{p.payload_hash}</code></p>
      </Section>

      <Section title="Fuentes y calidad de la información">
        <Table head={["Fuente", "Enlace", "Actualizado"]} dense rows={(p.details?.sources ?? []).map((s: any) => [
          s.name, <a key="l" href={s.url} target="_blank" rel="noreferrer" className="text-accent hover:underline">Abrir</a>, dateTime(s.updated)])} />
        <div className="mt-3 grid gap-2 text-sm text-ink-2 sm:grid-cols-2">
          <p>Muestra: {player.data_quality?.season_games} partidos esta temporada, {player.data_quality?.prev_season_games} la anterior.</p>
          <p>Calidad de datos: {player.data_quality?.label} ({num(player.data_quality?.score, 0)}/100) — {Object.entries(player.data_quality?.components ?? {}).map(([k, v]) => `${k.replace(/_/g, " ")} ${v}`).join(" · ")}</p>
        </div>
      </Section>
    </>
  );
}

function statOf(g: any, s: string): number {
  const v: Record<string, number> = { pts: g.pts, reb: g.reb, ast: g.ast, stl: g.stl, blk: g.blk, tpm: g.tpm, oreb: g.oreb, dreb: g.dreb };
  if (s in v) return v[s];
  if (s === "pra") return g.pts + g.reb + g.ast;
  if (s === "pr") return g.pts + g.reb;
  if (s === "pa") return g.pts + g.ast;
  if (s === "ra") return g.reb + g.ast;
  const tens = [g.pts, g.reb, g.ast, g.stl, g.blk].filter((x) => x >= 10).length;
  return s === "dd" ? Number(tens >= 2) : Number(tens >= 3);
}

function FactorBox({ title, items, tone }: { title: string; items: Factor[]; tone: "good" | "risk" }) {
  return (
    <Section title={title}>
      <div className="card divide-y divide-line/60">
        {items.length === 0 && <p className="p-4 text-sm text-ink-3">Ninguno relevante.</p>}
        {items.map((f, i) => (
          <div key={i} className="p-3">
            <div className="flex items-center justify-between gap-2">
              <span className={`text-sm font-medium ${tone === "good" ? "text-good-text" : f.kind === "aviso" ? "text-warning" : "text-serious"}`}>
                {tone === "good" ? "● " : f.kind === "aviso" ? "ⓘ " : "▲ "}{f.label}
              </span>
              {f.impact_pp !== 0 && <span className="tabular text-sm text-ink-2">{f.impact_pp > 0 ? "+" : ""}{f.impact_pp} pp</span>}
            </div>
            <p className="mt-0.5 text-xs text-ink-2">{f.detail}</p>
          </div>
        ))}
      </div>
    </Section>
  );
}
