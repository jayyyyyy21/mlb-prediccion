"use client";

import {
  Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Scatter,
  ScatterChart, Tooltip, XAxis, YAxis, ZAxis,
} from "recharts";

const S1 = "#338ced";
const S2 = "#e76624";
const MUTED = "#3a4054";
const INK2 = "#9aa1b2";
const tooltipStyle = {
  contentStyle: { background: "#1c2030", border: "1px solid #2a2f40", borderRadius: 8, color: "#eef0f5", fontSize: 12 },
  itemStyle: { color: "#eef0f5" },
  labelStyle: { color: "#9aa1b2" },
  cursor: { fill: "rgba(255,255,255,0.05)" },
};

/** Distribución simulada del valor con el umbral marcado. */
export function DistributionChart({ data, threshold }: { data: { value: number; p: number }[]; threshold: number }) {
  return (
    <ResponsiveContainer width="100%" height={220}>
      <BarChart data={data} barCategoryGap={2} margin={{ top: 10, right: 8, left: -18, bottom: 0 }}>
        <CartesianGrid vertical={false} />
        <XAxis dataKey="value" tickLine={false} axisLine={{ stroke: "#474747" }} />
        <YAxis tickFormatter={(v) => `${Math.round(v * 100)}%`} tickLine={false} axisLine={false} />
        <Tooltip {...tooltipStyle} formatter={(v: any) => [`${(Number(v) * 100).toFixed(1)} %`, "Probabilidad"]} labelFormatter={(l) => `Valor ${l}`} />
        <ReferenceLine x={threshold} stroke={INK2} strokeDasharray="4 3" label={{ value: `umbral ${threshold}`, fill: INK2, fontSize: 11, position: "top" }} />
        <Bar dataKey="p" radius={[4, 4, 0, 0]}>
          {data.map((d) => <Cell key={d.value} fill={d.value >= threshold ? S1 : MUTED} />)}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}

/** Probabilidad de alcanzar cada umbral (curva de supervivencia). */
export function LadderChart({ data, threshold }: { data: { threshold: number; probability: number }[]; threshold: number }) {
  return (
    <ResponsiveContainer width="100%" height={200}>
      <LineChart data={data} margin={{ top: 10, right: 12, left: -18, bottom: 0 }}>
        <CartesianGrid vertical={false} />
        <XAxis dataKey="threshold" tickLine={false} axisLine={{ stroke: "#474747" }} />
        <YAxis domain={[0, 1]} tickFormatter={(v) => `${Math.round(v * 100)}%`} tickLine={false} axisLine={false} />
        <Tooltip {...tooltipStyle} cursor={{ stroke: "#474747" }} formatter={(v: any) => [`${(Number(v) * 100).toFixed(1)} %`, "P(≥ umbral)"]} labelFormatter={(l) => `${l}+`} />
        <ReferenceLine y={0.6} stroke="#dc3c3d" strokeDasharray="4 3" label={{ value: "mínimo 60 %", fill: INK2, fontSize: 11, position: "insideTopRight" }} />
        <ReferenceLine x={threshold} stroke={INK2} strokeDasharray="2 3" />
        <Line type="monotone" dataKey="probability" stroke={S1} strokeWidth={2} dot={{ r: 4, fill: S1, stroke: "#151821", strokeWidth: 2 }} activeDot={{ r: 6 }} />
      </LineChart>
    </ResponsiveContainer>
  );
}

/** Registro de partidos recientes de una estadística frente a un umbral. */
export function GameLogChart({ data, threshold, label }: { data: { name: string; value: number }[]; threshold?: number; label: string }) {
  return (
    <ResponsiveContainer width="100%" height={200}>
      <BarChart data={data} barCategoryGap={2} margin={{ top: 10, right: 8, left: -18, bottom: 0 }}>
        <CartesianGrid vertical={false} />
        <XAxis dataKey="name" tickLine={false} axisLine={{ stroke: "#474747" }} interval="preserveStartEnd" />
        <YAxis tickLine={false} axisLine={false} allowDecimals={false} />
        <Tooltip {...tooltipStyle} formatter={(v: any) => [v, label]} />
        {threshold != null && <ReferenceLine y={threshold} stroke={INK2} strokeDasharray="4 3" label={{ value: `${threshold}`, fill: INK2, fontSize: 11, position: "right" }} />}
        <Bar dataKey="value" radius={[4, 4, 0, 0]}>
          {data.map((d, i) => <Cell key={i} fill={threshold == null || d.value >= threshold ? S1 : MUTED} />)}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}

type CalPoint = { bin: string; predicted: number; observed: number; n: number };

/** Calibración: probabilidad prevista vs frecuencia observada. Diagonal = calibración perfecta. */
export function CalibrationChart({ series }: { series: { name: string; data: CalPoint[]; slot: 1 | 2 }[] }) {
  return (
    <ResponsiveContainer width="100%" height={300}>
      <ScatterChart margin={{ top: 10, right: 16, left: -10, bottom: 10 }}>
        <CartesianGrid />
        <XAxis type="number" dataKey="predicted" domain={[0, 1]} tickFormatter={(v) => `${Math.round(v * 100)}%`} name="Prevista"
          label={{ value: "Probabilidad prevista", position: "insideBottom", offset: -4, fill: INK2, fontSize: 11 }} />
        <YAxis type="number" dataKey="observed" domain={[0, 1]} tickFormatter={(v) => `${Math.round(v * 100)}%`} name="Observada" />
        <ZAxis type="number" dataKey="n" range={[60, 260]} name="n" />
        <Tooltip {...tooltipStyle} cursor={{ stroke: "#474747" }}
          formatter={(v: any, name: any) => (name === "n" ? [v, "Predicciones"] : [`${(Number(v) * 100).toFixed(1)} %`, name])} />
        <ReferenceLine segment={[{ x: 0, y: 0 }, { x: 1, y: 1 }]} stroke="#474747" strokeDasharray="4 3" />
        <Legend wrapperStyle={{ fontSize: 12, color: INK2 }} />
        {series.map((s) => (
          <Scatter key={s.name} name={s.name} data={s.data} fill={s.slot === 1 ? S1 : S2} stroke="#151821" strokeWidth={2} />
        ))}
      </ScatterChart>
    </ResponsiveContainer>
  );
}

/** Perfil de equipo vs liga (dos series, leyenda + valores en tabla adjunta). */
export function ProfileChart({ data, valueKey, leagueKey, teamName, fmt }: {
  data: any[]; valueKey: string; leagueKey: string; teamName: string; fmt: (v: number) => string;
}) {
  return (
    <ResponsiveContainer width="100%" height={Math.max(220, data.length * 34)}>
      <BarChart data={data} layout="vertical" barCategoryGap={6} barGap={2} margin={{ top: 4, right: 16, left: 10, bottom: 0 }}>
        <CartesianGrid horizontal={false} />
        <XAxis type="number" tickFormatter={fmt} tickLine={false} axisLine={{ stroke: "#474747" }} />
        <YAxis type="category" dataKey="label" width={170} tickLine={false} axisLine={false} />
        <Tooltip {...tooltipStyle} formatter={(v: any, n: any) => [fmt(Number(v)), n]} />
        <Legend wrapperStyle={{ fontSize: 12 }} />
        <Bar dataKey={valueKey} name={teamName} fill={S1} radius={[0, 4, 4, 0]} />
        <Bar dataKey={leagueKey} name="Liga" fill={S2} radius={[0, 4, 4, 0]} />
      </BarChart>
    </ResponsiveContainer>
  );
}
