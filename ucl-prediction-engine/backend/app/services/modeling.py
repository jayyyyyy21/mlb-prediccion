"""Orquestación del modelo: hiperparámetros, backtest persistido y motor en caché."""
from __future__ import annotations

import logging
import threading
from datetime import datetime

from sqlalchemy import select

from ..db import BacktestRun, ModelState, SessionLocal, utcnow
import numpy as np

from ..models import backtest as bt
from ..models import calibration as cal
from ..models.dataset import load_rows
from ..models.engine import MODEL_VERSION, Engine, Hyper

log = logging.getLogger("modeling")
_lock = threading.Lock()
_engine: Engine | None = None
_engine_key: tuple | None = None


def get_hyper() -> Hyper:
    with SessionLocal() as s:
        st = s.get(ModelState, "hyper")
        if st:
            return Hyper(**st.value)
    return Hyper()


def set_state(key: str, value: dict) -> None:
    with SessionLocal() as s:
        row = s.get(ModelState, key) or ModelState(key=key, value=value)
        row.value = value
        s.merge(row)
        s.commit()


def get_state(key: str) -> dict | None:
    with SessionLocal() as s:
        st = s.get(ModelState, key)
        return st.value if st else None


def get_engine(force: bool = False) -> Engine:
    """Motor ajustado con todos los datos hasta ahora. Se reajusta si cambian los datos."""
    global _engine, _engine_key
    with _lock:
        rows = load_rows()
        key = (len(rows), rows[-1].match_id if rows else None, tuple(get_hyper().as_dict().items()))
        if _engine is None or force or key != _engine_key:
            log.info("Ajustando motor con %d partidos", len(rows))
            _engine = Engine(hyper=get_hyper()).fit(rows, utcnow())
            _engine_key = key
        return _engine


def market_probs_from_db() -> dict[str, dict]:
    """Probabilidades implícitas sin margen de cuotas verificadas guardadas (1X2 y más de 2,5)."""
    from ..db import Match
    out = {}
    with SessionLocal() as s:
        for m in s.execute(select(Match).where(Match.odds.is_not(None))).scalars():
            o = m.odds or {}
            if o.get("home") and o.get("draw") and o.get("away"):
                inv = [1 / o["home"], 1 / o["draw"], 1 / o["away"]]
                tot = sum(inv)
                rec = {"1x2": [x / tot for x in inv], "source": o.get("source"), "o25": None}
                if o.get("total_line") == 2.5 and o.get("over") and o.get("under"):
                    io, iu = 1 / o["over"], 1 / o["under"]
                    rec["o25"] = io / (io + iu)
                out[m.id] = rec
    return out


def _variants(recs: list[dict], pp: cal.PostProcessor) -> dict:
    """Compara modelo bruto, recalibrado, mercado y combinación sobre los mismos partidos."""
    if not recs:
        return {"n": 0}
    y = np.array([r["result"] for r in recs])
    raw = np.array([r["p"] for r in recs])
    calp = np.array([cal.apply_1x2(r["p"], pp.a1, pp.b1) for r in recs])
    out = {"n": len(recs), "1x2": {
        "model": {"log_loss": cal.logloss_1x2(raw, y), "brier": cal.brier_1x2(raw, y), "rps": cal.rps_1x2(raw, y)},
        "calibrated": {"log_loss": cal.logloss_1x2(calp, y), "brier": cal.brier_1x2(calp, y), "rps": cal.rps_1x2(calp, y)},
    }}
    mk = [i for i, r in enumerate(recs) if r.get("market")]
    if mk:
        mkt = np.array([recs[i]["market"] for i in mk])
        bl = np.array([pp.one_x_two(recs[i]["p"], recs[i]["market"]) for i in mk])
        ym = y[mk]
        out["1x2_with_odds"] = {
            "n": len(mk),
            "model": {"log_loss": cal.logloss_1x2(raw[mk], ym), "brier": cal.brier_1x2(raw[mk], ym), "rps": cal.rps_1x2(raw[mk], ym)},
            "calibrated": {"log_loss": cal.logloss_1x2(calp[mk], ym), "brier": cal.brier_1x2(calp[mk], ym), "rps": cal.rps_1x2(calp[mk], ym)},
            "market": {"log_loss": cal.logloss_1x2(mkt, ym), "brier": cal.brier_1x2(mkt, ym), "rps": cal.rps_1x2(mkt, ym)},
            "blend": {"log_loss": cal.logloss_1x2(bl, ym), "brier": cal.brier_1x2(bl, ym), "rps": cal.rps_1x2(bl, ym)},
        }
    yo = np.array([r["y_over_2_5"] for r in recs])
    po = np.array([r["p_over_2_5"] for r in recs])
    pco = np.array([cal.apply_platt(p, *pp.o25) for p in po])
    out["over_2_5"] = {"model": cal.logloss_bin(po, yo), "calibrated": cal.logloss_bin(pco, yo)}
    mo = [i for i, r in enumerate(recs) if r.get("market_o25") is not None]
    if mo:
        out["over_2_5_with_odds"] = {
            "n": len(mo),
            "model": cal.logloss_bin(po[mo], yo[mo]), "calibrated": cal.logloss_bin(pco[mo], yo[mo]),
            "market": cal.logloss_bin([recs[i]["market_o25"] for i in mo], yo[mo]),
            "blend": cal.logloss_bin([pp.over_2_5(recs[i]["p_over_2_5"], recs[i]["market_o25"]) for i in mo], yo[mo]),
        }
    yb = np.array([r["y_btts"] for r in recs])
    pb = np.array([r["p_btts"] for r in recs])
    out["btts"] = {"model": cal.logloss_bin(pb, yb), "calibrated": cal.logloss_bin([pp.btts_p(p) for p in pb], yb)}
    allp = calp.ravel()
    ally = np.zeros_like(calp)
    ally[np.arange(len(y)), y] = 1
    out["ece_1x2"] = {"model": cal.ece(raw.ravel(), ally.ravel()), "calibrated": cal.ece(allp, ally.ravel())}
    return out


def fit_postprocess(val_recs: list[dict], log_fn=print) -> dict:
    """Calibración (con partidos europeos) y pesos del mercado (con todos los partidos con cuotas)."""
    euro = [r for r in val_recs if r["league"] in bt.EVAL_LEAGUES]
    y = np.array([r["result"] for r in euro])
    a1, b1 = cal.fit_1x2(np.array([r["p"] for r in euro]), y)
    o25 = cal.fit_platt(np.array([r["p_over_2_5"] for r in euro]), np.array([r["y_over_2_5"] for r in euro]))
    btts = cal.fit_platt(np.array([r["p_btts"] for r in euro]), np.array([r["y_btts"] for r in euro]))
    params = {"cal_1x2": (a1, b1), "cal_over_2_5": o25, "cal_btts": btts, "calibration_n": len(euro)}
    mk = [r for r in val_recs if r.get("market")]
    if len(mk) >= 300:
        pm = np.array([cal.apply_1x2(r["p"], a1, b1) for r in mk])
        params["market_weight_1x2"] = cal.fit_pool(pm, np.array([r["market"] for r in mk]),
                                                   np.array([r["result"] for r in mk]))
        params["market_weight_n"] = len(mk)
    mo = [r for r in val_recs if r.get("market_o25") is not None]
    if len(mo) >= 300:
        pmo = np.array([[cal.apply_platt(r["p_over_2_5"], *o25), 1 - cal.apply_platt(r["p_over_2_5"], *o25)] for r in mo])
        pko = np.array([[r["market_o25"], 1 - r["market_o25"]] for r in mo])
        params["market_weight_over_2_5"] = cal.fit_pool(pmo, pko, np.array([1 - r["y_over_2_5"] for r in mo]))
    log_fn(f"Postproceso: {params}")
    return params


def all_model_leagues(rows) -> tuple[str, ...]:
    return tuple(sorted({r.league for r in rows if not r.league.endswith("_qual")}))


def run_tuning_and_backtest(val_start: datetime, val_end: datetime, test_start: datetime,
                            test_end: datetime | None = None, grid: list[Hyper] | None = None,
                            step_weeks: int = 2, log_fn=print) -> dict:
    from dataclasses import replace as _r
    rows = load_rows()
    market = market_probs_from_db()
    test_end = test_end or utcnow()
    log_fn(f"Validación {val_start.date()} → {val_end.date()} | {len(rows)} partidos | {len(market)} con cuotas")

    # 1) Hiperparámetros del modelo de goles (partidos europeos de validación)
    best, table = bt.tune(rows, val_start, val_end, grid or bt.DEFAULT_GRID, step_weeks=step_weeks, log=log_fn)
    log_fn(f"Mejor configuración: {best.as_dict()}")

    # 2) Córners / tiros a puerta
    count_table = []
    best_c, best_c_score = best, float("inf")
    cfgs = [_r(best, count_shrink=k, count_blend=w) for k, w in ((1.0, 0.25), (1.0, 0.5), (0.6, 0.25))]
    for h, sc in bt.eval_many(rows, cfgs, val_start, val_end, step_weeks):
        k, w = h.count_shrink, h.count_blend
        score = sc["corners_over_9_5"]["model"]["log_loss"] + sc["sot_over_8_5"]["model"]["log_loss"]
        count_table.append({"count_shrink": k, "count_blend": w, "score": score,
                            "corners_ll": sc["corners_over_9_5"]["model"]["log_loss"],
                            "sot_ll": sc["sot_over_8_5"]["model"]["log_loss"],
                            "corners_baseline_ll": sc["corners_over_9_5"]["baseline"]["log_loss"],
                            "sot_baseline_ll": sc["sot_over_8_5"]["baseline"]["log_loss"]})
        log_fn(f"  conteos shrink={k} blend={w} -> {score:.4f}")
        if score < best_c_score:
            best_c, best_c_score = h, score
    chosen = best_c
    log_fn(f"Configuración elegida: {chosen.as_dict()}")

    # 3) Recalibración y peso del mercado (validación, todas las ligas, semana a semana)
    leagues = all_model_leagues(rows)
    val_recs = bt.walk_forward(rows, chosen, val_start, val_end, leagues=leagues, step_weeks=1, market=market)
    log_fn(f"Validación completa: {len(val_recs)} partidos ({sum(1 for r in val_recs if r.get('market'))} con cuotas)")
    params = fit_postprocess(val_recs, log_fn)
    pp = cal.PostProcessor(params)

    # 4) Prueba (posterior, no usada para elegir nada)
    test_recs = bt.walk_forward(rows, chosen, test_start, test_end, leagues=leagues, step_weeks=1, market=market)
    euro_test = [r for r in test_recs if r["league"] in bt.EVAL_LEAGUES]
    dom_test = [r for r in test_recs if r["league"] not in bt.EVAL_LEAGUES]
    summary = bt.summarize(euro_test)
    summary["variants_europe"] = _variants(euro_test, pp)
    summary["variants_domestic"] = _variants(dom_test, pp)
    summary["variants_validation_europe"] = _variants([r for r in val_recs if r["league"] in bt.EVAL_LEAGUES], pp)
    cal_euro = [cal.apply_1x2(r["p"], pp.a1, pp.b1) for r in euro_test]
    flat_p = [x for q in cal_euro for x in q]
    flat_y = [int(r["result"] == k) for r in euro_test for k in range(3)]
    summary["result_1x2"]["calibration_after"] = bt._calibration(flat_p, flat_y)
    log_fn(f"Prueba Europa: {summary['variants_europe']}")
    payload = {
        "model_version": MODEL_VERSION,
        "chosen_hyper": chosen.as_dict(),
        "postprocess": params,
        "validation": {"period": [val_start.isoformat(), val_end.isoformat()], "grid": table,
                       "count_grid": count_table, "style_adjust_used": False,
                       "n_matches": len(val_recs)},
        "test": summary,
        "test_records": euro_test[-400:],
        "notes": [
            "Hiperparámetros, recalibración y peso del mercado se eligieron solo con el periodo de validación; "
            "el periodo de prueba es posterior y no se usó para elegir nada.",
            "Métricas principales sobre partidos de UCL, UEL y UECL. La recalibración se ajusta con partidos europeos; "
            "el peso del mercado, con todos los partidos de validación que tienen cuotas de cierre.",
            "Cuotas: ESPN (DraftKings) en competiciones europeas desde 2026; football-data.co.uk (cierre, preferente "
            "Pinnacle) en ligas domésticas.",
            "Referencia ingenua = frecuencias observadas en competiciones europeas del último año.",
            "El ajuste táctico por estilo no se reevaluó en esta versión: no mejoró la validación anterior y sigue desactivado.",
        ],
    }
    set_state("hyper", chosen.as_dict())
    set_state("postprocess", params)
    with SessionLocal() as s:
        s.add(BacktestRun(model_version=MODEL_VERSION, payload=payload))
        s.commit()
    return payload


def latest_backtest() -> dict | None:
    with SessionLocal() as s:
        r = s.execute(select(BacktestRun).order_by(BacktestRun.id.desc()).limit(1)).scalar_one_or_none()
        if r is None:
            return None
        p = dict(r.payload)
        p["created_at"] = r.created_at.isoformat()
        return p
