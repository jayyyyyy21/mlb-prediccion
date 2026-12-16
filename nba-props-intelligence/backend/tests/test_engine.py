import numpy as np
import pandas as pd
import pytest

from app.engine.analyze import tier
from app.engine.calibration import fit_isotonic
from app.engine.features import Frames, build_features, decayed_prev_sum
from app.engine.models import fit_engine
from app.engine.simulate import LADDERS, prepare, simulate
from app.ingest import classify_shot
from app.sources.espn import strip_betting

from .synthetic import make_frames


def test_strip_betting_removes_odds_recursively():
    raw = {"header": {"x": 1, "odds": [1]}, "odds": {"spread": -3}, "pickcenter": [], "boxscore": {"players": [{"odds": 2, "a": 1}]}}
    clean = strip_betting(raw)
    assert "odds" not in clean and "pickcenter" not in clean
    assert "odds" not in clean["header"] and clean["boxscore"]["players"][0] == {"a": 1}


def test_decayed_sum_excludes_current_row_and_respects_groups():
    v = np.array([1.0, 2.0, 3.0, 10.0, 20.0])
    g = np.array(["a", "a", "a", "b", "b"])
    out = decayed_prev_sum(v, g, halflife=1.0)  # w = 0.5
    assert out[0] == 0 and out[3] == 0  # primera fila de cada grupo: sin historial
    assert out[1] == pytest.approx(1.0)
    assert out[2] == pytest.approx(2.0 + 0.5 * 1.0)
    assert out[4] == pytest.approx(10.0)


def test_classify_shot():
    assert classify_shot("Driving Layup Shot", "X makes driving layup", 2) == ("rim", ["act_drive"])
    assert classify_shot("Jump Shot", "X misses 25-foot three point jumper", 3)[0] == "three_cs"
    assert classify_shot("Pullup Jump Shot", "X makes 26-foot three point pullup", 3)[0] == "three_pu"
    assert classify_shot("Jump Shot", "X makes 18-foot jumper", 2)[0] == "mid"
    z, acts = classify_shot("Turnaround Hook Shot", "X makes 8-foot hook", 2)
    assert z == "paint" and "act_post" in acts


@pytest.fixture(scope="module")
def frames() -> Frames:
    return make_frames()


@pytest.fixture(scope="module")
def features(frames):
    return build_features(frames)


def test_no_future_leakage(frames, features):
    """Alterar partidos posteriores a una fecha no puede cambiar las variables de partidos anteriores o de esa fecha."""
    cut = frames.pg["start_time"].sort_values().unique()[100]
    pg2 = frames.pg.copy()
    later = pg2["start_time"] > cut
    for c in ("pts", "ast", "dreb", "minutes"):
        pg2.loc[later, c] = pg2.loc[later, c] * 3
    tg2 = frames.tg.copy()
    tg2.loc[tg2["start_time"] > cut, ["pts", "possessions", "opp_pts"]] *= 3
    f2 = build_features(Frames(pg=pg2, tg=tg2, sp=frames.sp))
    cols = ["S20_pts", "S20_min", "L5_pts", "min_ew5", "lgpos_pts", "defpos_pts", "op_def_pts", "tm_pace", "vac_pts", "exp_margin_raw"]
    key = ["game_id", "player_id"]
    a = features[features["start_time"] <= cut].sort_values(key)[key + cols].reset_index(drop=True)
    b = f2[f2["start_time"] <= cut].sort_values(key)[key + cols].reset_index(drop=True)
    pd.testing.assert_frame_equal(a, b)


@pytest.fixture(scope="module")
def engine_models(features):
    before = features["start_time"].max() + pd.Timedelta(days=1)
    return fit_engine(features, before)


def test_model_selection_records_scores(engine_models):
    for st, m in engine_models.stats.items():
        assert m.chosen in ("base", "glm", "xgb")
        assert {"base", "glm", "xgb"} <= set(m.scores)
        assert m.scores[m.chosen] == min(m.scores["base"], m.scores["glm"], m.scores["xgb"])
        assert m.dispersion > 0
    c = engine_models.corr
    assert np.allclose(np.diag(c), 1) and np.all(np.linalg.eigvalsh(c) > 0)


def test_simulation_coherence(engine_models, features):
    rows = features[features["played"] & (features["n_prev_games"] >= 10)].tail(3)
    P = prepare(engine_models, rows)
    sim = simulate(engine_models, P, 0, 20000, seed=1)
    s = sim.samples
    assert np.all(s["reb"] == s["oreb"] + s["dreb"])
    assert np.all(s["pra"] == s["pts"] + s["reb"] + s["ast"])
    assert np.all(s["pts"] >= 3 * s["tpm"])
    assert np.all((sim.minutes >= 0) & (sim.minutes <= 53))
    # P(X >= k) no crece con k
    for st, ladder in LADDERS.items():
        probs = [np.mean(s[st] >= k) for k in ladder]
        assert all(x >= y - 1e-12 for x, y in zip(probs, probs[1:]))
    # mismas semillas => mismos resultados (reproducible y auditable)
    sim2 = simulate(engine_models, P, 0, 20000, seed=1)
    assert np.array_equal(sim2.samples["pts"], s["pts"])


def test_tiers_and_no_certainty():
    assert tier(0.96) == "Excepcional" and tier(0.91) == "Muy alta" and tier(0.85) == "Alta"
    assert tier(0.75) == "Moderada-alta" and tier(0.65) == "Moderada" and tier(0.5) == "Descartada"
    from app.config import settings

    assert settings.max_probability < 1.0


def test_isotonic_calibration_is_monotone():
    rng = np.random.default_rng(0)
    p = rng.uniform(0.3, 1, 5000)
    y = (rng.uniform(size=5000) < p * 0.9).astype(float)
    x, yy = fit_isotonic(p, y)
    assert all(b >= a for a, b in zip(yy, yy[1:]))
    assert fit_isotonic(p[:100], y[:100]) is None  # muestra insuficiente => sin calibración
