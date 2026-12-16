"""Liga sintética reproducible para pruebas (no se usa en producción)."""
import numpy as np
import pandas as pd

from app.engine.features import Frames

TEAMS = ["1", "2", "7", "13", "24", "26"]  # ids reales para que existan sedes en arenas.py


def make_frames(n_games: int = 160, seed: int = 0) -> Frames:
    rng = np.random.default_rng(seed)
    players = {t: [f"{t}{j:02d}" for j in range(9)] for t in TEAMS}
    pos = ["G", "G", "F", "F", "C", "G", "F", "C", "F"]
    skill = {p: rng.uniform(0.3, 1.2) for t in TEAMS for p in players[t]}
    base_min = [34, 33, 32, 30, 28, 22, 18, 14, 9]
    start = pd.Timestamp("2025-11-01", tz="UTC")
    pg, tg, sp = [], [], []
    for g in range(n_games):
        h, a = rng.choice(TEAMS, 2, replace=False)
        t = start + pd.Timedelta(hours=20 * g)
        gid = f"G{g:04d}"
        scores = {}
        totals = {}
        for team, opp, home in ((h, a, True), (a, h, False)):
            tot = dict(pts=0, fga=0, fgm=0, tpa=0, tpm=0, fta=0, ftm=0, oreb=0, dreb=0, reb=0, ast=0, stl=0, blk=0, tov=0, pf=0)
            for j, p in enumerate(players[team]):
                mins = float(max(0, round(rng.normal(base_min[j], 4))))
                k = skill[p] * mins / 36
                row = dict(
                    game_id=gid, player_id=p, team_id=team, opp_id=opp, home=home, starter=j < 5, dnp=mins == 0,
                    position=pos[j], minutes=mins, pts=int(rng.poisson(20 * k)), tpm=int(rng.poisson(1.8 * k)),
                    tpa=0, fga=int(rng.poisson(15 * k)), fgm=0, fta=int(rng.poisson(4 * k)), ftm=0,
                    oreb=int(rng.poisson(1.5 * k)), dreb=int(rng.poisson(5 * k)), ast=int(rng.poisson(4 * k)),
                    stl=int(rng.poisson(1 * k)), blk=int(rng.poisson(0.7 * k)), tov=int(rng.poisson(2 * k)), pf=int(rng.poisson(2.5 * mins / 36)),
                    plus_minus=0, dnp_reason=None, start_time=t, local_date=str(t.date()), season=2026, season_type=2,
                    home_id=h, away_id=a, synthetic=False,
                )
                row["tpa"] = row["tpm"] + int(rng.poisson(2 * k))
                row["fgm"] = min(row["fga"], (row["pts"] - row["tpm"]) // 2)
                row["ftm"] = int(row["fta"] * 0.75)
                row["reb"] = row["oreb"] + row["dreb"]
                pg.append(row)
                for c in tot:
                    tot[c] += row[c]
            totals[team] = tot
            scores[team] = tot["pts"]
        for r in pg[-18:]:
            r["home_score"], r["away_score"], r["periods"] = scores[h], scores[a], 4
        for team, opp, home in ((h, a, True), (a, h, False)):
            tt = totals[team]
            poss = tt["fga"] - tt["oreb"] + tt["tov"] + 0.44 * tt["fta"]
            tg.append(dict(game_id=gid, team_id=team, opp_id=opp, home=home, start_time=t, local_date=str(t.date()),
                           season=2026, venue_team=h, synthetic=False, possessions=poss, minutes=240,
                           opp_pts=scores[opp], **tt))
            for p in players[team]:
                for cat in ("rim", "three_cs", "mid"):
                    att = int(rng.poisson(3))
                    sp.append(dict(game_id=gid, player_id=p, team_id=team, opp_id=opp, game_date=t, category=cat,
                                   attempts=att, makes=att // 2, points=(att // 2) * (3 if cat.startswith("three") else 2), assisted=0))
    return Frames(pg=pd.DataFrame(pg), tg=pd.DataFrame(tg), sp=pd.DataFrame(sp))
