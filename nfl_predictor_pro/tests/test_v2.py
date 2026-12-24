"""Pruebas de la versión 2: mercado, crítico, simulación por posesiones e independencia del modelo deportivo."""
import numpy as np
import pytest

from app.critic import critique
from app.market import crossed, implied, no_vig, spread_prob
from app.simulate import simulate_v2
from app.sources.nflverse import BETTING_COLUMNS
from app.v2features import V2_FEATURES


def test_sport_model_has_no_market_inputs():
    joined = " ".join(V2_FEATURES)
    for col in BETTING_COLUMNS:
        assert col not in joined
    assert not any(k in joined for k in ("spread", "moneyline", "odds", "vegas", "total_line", "market", "mkt"))


def test_implied_and_no_vig():
    assert implied(-110) == pytest.approx(110 / 210)
    assert implied(150) == pytest.approx(0.4)
    p, vig = no_vig(-110, -110)
    assert p == pytest.approx(0.5) and vig == pytest.approx(2 * 110 / 210 - 1)
    p, vig = no_vig(-300, 250)
    assert 0.7 < p < 0.75 and vig > 0
    assert no_vig(None, 120) == (None, None)


def test_spread_prob_and_key_numbers():
    assert spread_prob(0) == pytest.approx(0.5)
    assert spread_prob(7) > 0.65 and spread_prob(-7) < 0.35
    assert crossed(2.5, 3.5, [3, 7]) == [3]
    assert crossed(-2.5, 7, [3, 7]) == [0, 3, 7]  # cambió el favorito
    assert crossed(3, 3, [3, 7]) == []


def _ctx(**kw):
    base = {"home": "AAA", "away": "BBB", "p_sport": 0.62, "p_market": 0.6, "p_final": 0.61, "margin_home": 3.0,
            "contrib_home": [], "contrib_away": [], "matchups": [], "inj_home": {}, "inj_away": {},
            "model_votes": {}, "movement": None, "weather_known": True, "official_report": True,
            "min_games": 10, "new_qb": [], "scenarios": []}
    return base | kw


def test_critic_never_changes_probabilities():
    ctx = _ctx(p_market=0.45)
    before = dict(ctx)
    out = critique(ctx)
    assert ctx == before
    assert not any(k.startswith("p_") for k in out)
    assert any("mercado" in c for c in out["contradictions"])


def test_critic_flags_uncertain_and_flip_scenarios():
    out = critique(_ctx(p_final=0.52, p_sport=0.52, p_market=0.52, margin_home=1.0,
                        scenarios=[{"label": "QB local no juega", "delta_margin_home": -4.0}]))
    assert out["verdict"].startswith("Incierto")
    assert any("ganaría BBB" in f for f in out["flip_conditions"])


def test_simulate_v2_means_and_probabilities():
    r = simulate_v2(27.0, 20.0, 11.0, 9.5, 9.5, 0.0, n=20000, seed=3)
    assert abs(r["mean_a"] - 27.0) < 1.0 and abs(r["mean_b"] - 20.0) < 1.0
    assert r["p_a"] + r["p_b"] + r["p_tie"] == pytest.approx(1.0, abs=1e-6)
    assert r["p_a"] > 0.6


def test_simulate_v2_scenarios_shift_points():
    a = simulate_v2(24.0, 24.0, 11.0, 9.5, 9.5, 0.0, n=20000, seed=5)
    b = simulate_v2(24.0, 24.0, 11.0, 9.5, 9.5, 0.0, n=20000, seed=5, scenarios=[(0.5, 0.0, 0.0), (0.5, -6.0, 0.0)])
    assert b["mean_a"] < a["mean_a"] - 2.0
    assert b["p_a"] < a["p_a"]


def test_simulate_v2_symmetric():
    r = simulate_v2(22.0, 22.0, 11.0, 9.5, 9.5, 0.0, n=40000, seed=11)
    assert abs(r["p_a"] - r["p_b"]) < 0.02
    assert np.isfinite(r["margin_sd"])


def test_weather_parse_and_adjustment(monkeypatch):
    from app import weather_effect as we
    assert we.parse("Rain Temp: 53° F, Humidity: 87%") == (True, False)
    assert we.parse("Cloudy, 20% chance of rain Temp: 50° F") == (False, False)
    assert we.parse("Light snow Temp: 28° F") == (False, True)
    monkeypatch.setattr(we, "effect", lambda: {"adopted": True, "coef_total": -6.0, "coef_se": 1.0, "n_rain": 100})
    adj = we.adjustment({"outdoor": True, "precip_prob": 50, "temp": 55}, played=False)
    assert adj["total"] == pytest.approx(-3.0) and adj["points_each"] == pytest.approx(-1.5)
    assert we.adjustment({"outdoor": False, "precip_prob": 90, "temp": 55}, played=False) is None
    assert we.adjustment({"outdoor": True, "precip_prob": 90, "temp": 55}, played=True) is None
    snow = we.adjustment({"outdoor": True, "precip_prob": 90, "temp": 28}, played=False)
    assert snow["total"] == 0 and snow["snow"]
