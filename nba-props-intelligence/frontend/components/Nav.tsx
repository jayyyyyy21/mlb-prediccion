"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";

const LINKS = [
  ["/", "Hoy"], ["/props", "Props"], ["/rankings", "Rankings"], ["/calendario", "Calendario"], ["/equipos", "Equipos"],
  ["/lesiones", "Lesiones"], ["/riesgos", "Riesgos y descartes"], ["/historial", "Historial"], ["/rendimiento", "Rendimiento"],
  ["/estado", "Fuentes"],
];

export function Nav() {
  const path = usePathname();
  const router = useRouter();
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  return (
    <header className="sticky top-0 z-20 border-b border-line bg-page/90 backdrop-blur">
      <div className="mx-auto flex max-w-7xl items-center gap-4 px-4 py-3">
        <Link href="/" className="flex items-center gap-2 font-bold tracking-tight">
          <img src="/icon.svg" alt="" width={28} height={28} />
          <span>NBA PROPS <span className="text-accent">INTELLIGENCE</span></span>
        </Link>
        <form className="ml-auto hidden sm:block" onSubmit={(e) => { e.preventDefault(); if (q.trim()) router.push(`/buscar?q=${encodeURIComponent(q.trim())}`); }}>
          <input aria-label="Buscar jugador" placeholder="Buscar jugador…" value={q} onChange={(e) => setQ(e.target.value)} className="w-56" />
        </form>
        <button className="ml-auto sm:hidden chip" onClick={() => setOpen(!open)} aria-expanded={open}>Menú</button>
      </div>
      <nav className={`${open ? "block" : "hidden"} sm:block mx-auto max-w-7xl overflow-x-auto px-4 pb-2`}>
        <ul className="flex flex-col gap-1 sm:flex-row sm:gap-1">
          {LINKS.map(([href, label]) => {
            const active = href === "/" ? path === "/" : path.startsWith(href);
            return (
              <li key={href}>
                <Link href={href} onClick={() => setOpen(false)}
                  className={`block whitespace-nowrap rounded-md px-3 py-1.5 text-sm ${active ? "bg-surface-2 text-ink" : "text-ink-2 hover:text-ink"}`}>
                  {label}
                </Link>
              </li>
            );
          })}
          <li className="sm:hidden">
            <form onSubmit={(e) => { e.preventDefault(); if (q.trim()) { setOpen(false); router.push(`/buscar?q=${encodeURIComponent(q.trim())}`); } }}>
              <input aria-label="Buscar jugador" placeholder="Buscar jugador…" value={q} onChange={(e) => setQ(e.target.value)} className="w-full" />
            </form>
          </li>
        </ul>
      </nav>
    </header>
  );
}
