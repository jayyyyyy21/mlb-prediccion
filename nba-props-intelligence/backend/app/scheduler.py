"""Tareas programadas (APScheduler).

  * Cada 30 min entre 9:00 y 23:30 (hora del Este): recalcular la jornada (lesiones, alineaciones, rotaciones).
  * Cada hora: ingerir boxscores finalizados y calificar predicciones.
  * Lunes 6:00: backtest cronológico completo y recalibración.
"""
from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler

from .config import settings

log = logging.getLogger(__name__)
_sched: BackgroundScheduler | None = None


def _run_day():
    from .pipeline import run_day

    log.info("run_day: %s", run_day(reason="Actualización programada (lesiones, alineaciones y rotaciones)"))


def _refresh():
    from .pipeline import refresh_results

    log.info("refresh_results: %s", refresh_results())


def _backtest():
    from .engine.backtest import run_backtest
    from .ingest import today_et

    start = f"{today_et().year - 1}-12-01"
    log.info("backtest: %s", run_backtest(start))


def start_scheduler() -> BackgroundScheduler:
    global _sched
    if _sched:
        return _sched
    s = BackgroundScheduler(timezone=settings.timezone, job_defaults={"coalesce": True, "max_instances": 1})
    s.add_job(_run_day, "cron", hour="9-23", minute="5,35", id="run_day")
    s.add_job(_refresh, "cron", minute=50, id="refresh_results")
    s.add_job(_backtest, "cron", day_of_week="mon", hour=6, minute=10, id="backtest")
    s.start()
    _sched = s
    return s
