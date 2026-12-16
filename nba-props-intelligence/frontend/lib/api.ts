"use client";

import { useEffect, useState } from "react";

export type TeamRef = { id: string; abbr?: string; name?: string; logo?: string | null; color?: string | null };

export type Factor = { label: string; detail: string; impact_pp: number; kind?: string; scenario_prob?: number; conditional_probability?: number };

export type Pred = {
  id: number; key: string; version: number; game_id: string; date: string; player_id: string; player_name: string;
  team: TeamRef; opponent: TeamRef; home: boolean; stat: string; stat_label: string; threshold: number; probability: number;
  projection: number; median: number; projected_minutes: number; tier: string; risk_level: string; data_quality: number;
  data_quality_label?: string; consistency: number; hit_rate_l10: string | null; status: string; discard_reason: string | null;
  created_at: string; game_start: string; locked: boolean; actual: number | null; hit: boolean | null; void_reason: string | null;
  n_sims: number; model_version: string; payload_hash: string; label: string; favorable?: Factor[]; risks?: Factor[];
  hits?: Record<string, string | number | null>; probability_without_context?: number; calibrated?: boolean;
  details?: any; versions?: any[]; changes?: Change[];
};

export type Change = {
  key: string; game_id: string; date: string; player_name: string; stat: string; stat_label: string; threshold: number;
  old_probability: number | null; new_probability: number | null; old_status: string | null; new_status: string | null;
  reason: string; changed_at: string;
};

export type Game = {
  id: string; date: string; start_time: string; status: string; home: TeamRef; away: TeamRef; home_score: number | null;
  away_score: number | null; venue: string | null; link: string; n_props?: number;
};

export async function api<T = any>(path: string): Promise<T> {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) {
    let msg = `${r.status}`;
    try { msg = (await r.json()).detail ?? msg; } catch {}
    throw new Error(msg);
  }
  return r.json();
}

export function useApi<T = any>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (!path) return;
    let alive = true;
    setLoading(true);
    setError(null);
    api<T>(path)
      .then((d) => alive && setData(d))
      .catch((e) => alive && setError(String(e.message || e)))
      .finally(() => alive && setLoading(false));
    return () => { alive = false; };
  }, [path]);
  return { data, error, loading };
}

export function todayET(): string {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
  return parts;
}

export const pct = (p: number | null | undefined, d = 1) => (p == null ? "—" : `${(p * 100).toFixed(d)} %`);
export const num = (x: number | null | undefined, d = 1) => (x == null || Number.isNaN(x) ? "—" : x.toFixed(d));
export const timeET = (iso: string) =>
  new Intl.DateTimeFormat("es-MX", { timeZone: "America/New_York", hour: "2-digit", minute: "2-digit" }).format(new Date(iso)) + " ET";
export const dateTime = (iso: string | null | undefined) =>
  iso ? new Intl.DateTimeFormat("es-MX", { dateStyle: "medium", timeStyle: "short" }).format(new Date(iso)) : "—";

export const STATS: { key: string; label: string }[] = [
  { key: "pts", label: "Puntos" }, { key: "reb", label: "Rebotes" }, { key: "ast", label: "Asistencias" },
  { key: "blk", label: "Tapones" }, { key: "stl", label: "Robos" }, { key: "tpm", label: "Triples" },
  { key: "oreb", label: "Reb. ofensivos" }, { key: "dreb", label: "Reb. defensivos" }, { key: "pra", label: "PTS+REB+AST" },
  { key: "pr", label: "PTS+REB" }, { key: "pa", label: "PTS+AST" }, { key: "ra", label: "REB+AST" },
  { key: "dd", label: "Doble-doble" }, { key: "td", label: "Triple-doble" },
];

export function tierColor(p: number): string {
  if (p >= 0.9) return "text-good-text";
  if (p >= 0.8) return "text-series-1";
  if (p >= 0.7) return "text-ink";
  return "text-ink-2";
}
