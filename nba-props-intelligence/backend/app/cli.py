"""Línea de comandos.

  python -m app.cli init                         # crear tablas y equipos
  python -m app.cli backfill 2025-10-20 2026-06-25
  python -m app.cli backtest 2025-12-01 [--sims 4000]
  python -m app.cli run [--date 2026-12-15] [--sims 50000]
  python -m app.cli refresh                      # boxscores finalizados + calificación
  python -m app.cli injuries
"""
from __future__ import annotations

import argparse
import json
import logging
import warnings
from datetime import date


def main() -> None:
    warnings.simplefilter("ignore")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="nba-props")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    b = sub.add_parser("backfill")
    b.add_argument("start")
    b.add_argument("end")
    bt = sub.add_parser("backtest")
    bt.add_argument("start")
    bt.add_argument("--end")
    bt.add_argument("--sims", type=int, default=4000)
    r = sub.add_parser("run")
    r.add_argument("--date")
    r.add_argument("--sims", type=int)
    sub.add_parser("refresh")
    sub.add_parser("injuries")
    a = ap.parse_args()

    from .db import init_db

    init_db()
    if a.cmd == "init":
        from .ingest import sync_teams

        print(sync_teams(), "equipos")
    elif a.cmd == "backfill":
        from .ingest import backfill, sync_teams

        sync_teams()
        print(backfill(date.fromisoformat(a.start), date.fromisoformat(a.end)))
    elif a.cmd == "backtest":
        from .engine.backtest import run_backtest

        print(run_backtest(a.start, a.end, n_sims=a.sims))
    elif a.cmd == "run":
        from .pipeline import run_day

        print(json.dumps(run_day(date.fromisoformat(a.date) if a.date else None, reason="Ejecución manual", n_sims=a.sims), indent=2))
    elif a.cmd == "refresh":
        from .pipeline import refresh_results

        print(refresh_results())
    elif a.cmd == "injuries":
        from .ingest import refresh_injuries

        print(refresh_injuries())


if __name__ == "__main__":
    main()
