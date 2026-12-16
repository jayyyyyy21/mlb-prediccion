"use client";
export function DatePick({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const shift = (d: number) => {
    const x = new Date(value + "T12:00:00");
    x.setDate(x.getDate() + d);
    onChange(x.toISOString().slice(0, 10));
  };
  return (
    <div className="flex items-center gap-2">
      <button className="chip hover:text-ink" onClick={() => shift(-1)} aria-label="Día anterior">←</button>
      <input type="date" value={value} onChange={(e) => onChange(e.target.value)} aria-label="Fecha de la jornada" />
      <button className="chip hover:text-ink" onClick={() => shift(1)} aria-label="Día siguiente">→</button>
    </div>
  );
}
