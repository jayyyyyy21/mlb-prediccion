"""Pruebas de humo de la API. Requieren datos descargados (python -m app.cli init)."""
import os

import pytest

from app.config import DB_PATH

pytestmark = pytest.mark.skipif(not DB_PATH.exists(), reason="sin base de datos local")
os.environ["NFLPP_AUTO_UPDATE_HOURS"] = "0"
os.environ["NFLPP_WEATHER"] = "false"


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c


def test_status(client):
    r = client.get("/api/status")
    assert r.status_code == 200 and r.json()["model_ready"]


def test_week_predictions(client):
    d = client.get("/api/predictions").json()
    assert d["games"]
    for g in d["games"]:
        p = g["projection"]
        assert abs(p["p_home"] + p["p_away"] + p["p_tie"] - 1) < 1e-3
        assert 3 <= p["home_points"] <= 60 and 3 <= p["away_points"] <= 60
        assert g["confidence"] in ("Alto", "Moderado", "Bajo")


def test_simulator_qb_absence_lowers_points(client):
    base = client.post("/api/simulate", json={"home": "KC", "away": "BUF", "neutral": True}).json()
    qb = next(p for p in base["key_players"]["home"] if p["position"] == "QB")
    out = client.post("/api/simulate", json={"home": "KC", "away": "BUF", "neutral": True,
                                             "out_home": [qb["gsis_id"]]}).json()
    assert out["projection"]["home_points"] <= base["projection"]["home_points"]


def test_export_csv(client):
    r = client.get("/api/export?fmt=csv")
    assert r.status_code == 200 and "prob_local" in r.text


def test_upset_flag_matches_probability(client):
    for g in client.get("/api/predictions").json()["games"]:
        u = g["upset_risk"]
        fav = max(g["projection"]["p_home"] + g["projection"]["p_tie"] / 2,
                  g["projection"]["p_away"] + g["projection"]["p_tie"] / 2)
        if fav < u["threshold"] - 1e-6:
            assert u["flag"] and u["reasons"]
        if not u["reasons"]:
            assert not u["flag"]


def test_v2_views(client):
    st = client.get("/api/status").json()
    for path in ("/api/radar", "/api/market", "/api/audit"):
        r = client.get(path)
        assert r.status_code == 200, path
    rad = client.get("/api/radar").json()
    idx = [g["index"] for g in rad["games"]]
    assert idx == sorted(idx, reverse=True)
    for g in rad["games"]:
        assert 0 <= g["index"] <= 50.0001
    aud = client.get("/api/audit").json()
    if aud["evaluation"]:
        assert aud["evaluation"]["test_table"]["original"]["games"] == aud["evaluation"]["test_table"]["market"]["games"]
    assert st["model_version"] in ("v1", "v2")


def test_v2_probabilities_consistent(client):
    d = client.get("/api/predictions").json()
    for g in d["games"]:
        p = g["projection"]
        assert p["p_home"] + p["p_away"] + p["p_tie"] == pytest.approx(1.0, abs=2e-3)
        if p.get("p_final") is not None:
            assert p["p_home"] == pytest.approx(p["p_final"] * (1 - p["p_tie"]), abs=2e-3)
            assert g["original"]["p_home"] is not None
