from datetime import timedelta

import pytest

from app.db import Prediction, SessionLocal, init_db, utcnow
from app import pipeline  # registra el guardián de inmutabilidad


def _pred(start):
    return Prediction(
        key="g:p:pts:20", version=1, superseded=False, game_id="g", local_date="2026-12-15", player_id="p",
        player_name="X", team_id="1", opp_id="2", home=True, stat="pts", threshold=20, probability=0.8,
        probability_raw=0.8, projection=24, projection_median=24, projected_minutes=34, tier="Alta", risk_level="Bajo",
        data_quality=90, consistency=0.8, status="published", details={}, n_sims=1000, model_version="t",
        payload_hash="h", game_start=start,
    )


def test_predictions_are_immutable_and_locked_at_tipoff():
    init_db()
    with SessionLocal() as s:
        future = _pred(utcnow() + timedelta(hours=2))
        past = _pred(utcnow() - timedelta(hours=1))
        past.key = "g:p:pts:25"
        s.add_all([future, past])
        s.commit()
        # cambiar la probabilidad nunca está permitido (se crea una versión nueva)
        future.probability = 0.9
        with pytest.raises(PermissionError):
            s.commit()
        s.rollback()
        # retirar (superseded) antes del partido: permitido
        future.superseded = True
        s.commit()
        # tras el inicio: bloqueada
        past.superseded = True
        with pytest.raises(PermissionError):
            s.commit()
        s.rollback()
        # registrar el resultado sí está permitido
        past.actual, past.hit, past.graded_at = 27.0, True, utcnow()
        s.commit()
        # nunca se borran
        s.delete(past)
        with pytest.raises(PermissionError):
            s.commit()
