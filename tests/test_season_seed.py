"""Hardcoded last-season seed: loading, matching, no duplicates, rank prior, profile payload."""
import json

from root import db
from models.fantasy import Athlete, PlayerSeasonStat, Sport
from fantaball.nba import ingest, seed
from tests.helpers import TODAY
from tests.mock_provider import MockNBAProvider


def _write(tmp_path, players):
    f = tmp_path / "seed.json"
    f.write_text(json.dumps(dict(season=2025, label="t", source="test", players=players)))
    return f


def _rec(name, team, pts, gp=70, pos="PG"):
    return dict(bbref_id=name.lower().replace(" ", "")[:7] + "01", name=name, age=25, pos=pos, team=team,
                stats=dict(gp=gp, gs=gp, min=30.0, pts=pts, reb=5.0, ast=5.0, stl=1.0, blk=0.5, tov=2.0, fg3m=1.0))


def test_seed_creates_players_attaches_stats_and_is_idempotent(world, tmp_path):
    p = MockNBAProvider(today=TODAY)
    ingest.job_teams_players(p)
    sport = db.session.scalar(db.select(Sport).where(Sport.code == "nba"))
    abbr = db.session.scalar(db.select(db.text("abbr")).select_from(db.text("pro_teams")).limit(1))
    f = _write(tmp_path, [_rec("Zed Starr", abbr, 30.0), _rec("Amy Bench", abbr, 6.0), _rec("Gary Trent Jr.", abbr, 12.0)])
    c = seed.load_seed(sport, f)
    assert c["created"] == 3 and c["stats"] == 3
    again = seed.load_seed(sport, f)
    assert again["created"] == 0 and again["stats"] == 0 and db.session.scalar(db.select(db.func.count(PlayerSeasonStat.id))) == 3
    star = db.session.scalar(db.select(Athlete).where(Athlete.name == "Zed Starr"))
    bench = db.session.scalar(db.select(Athlete).where(Athlete.name == "Amy Bench"))
    assert star.rank < bench.rank                                        # last season's production sets the preseason ranking


def test_live_provider_adopts_seed_player_without_duplicate(world, tmp_path):
    p = MockNBAProvider(today=TODAY)
    ingest.job_teams_players(p)
    sport = db.session.scalar(db.select(Sport).where(Sport.code == "nba"))
    live = db.session.scalars(db.select(Athlete).where(Athlete.provider == "mock")).first()
    seed_team = live.pro_team.abbr
    seed.load_seed(sport, _write(tmp_path, [_rec("Brand New", seed_team, 20.0)]))
    created = db.session.scalar(db.select(Athlete).where(Athlete.name == "Brand New"))
    assert created.provider == "seed"
    from dataclasses import replace
    rec = replace(p._players[0], first_name="Brand", last_name="New", provider_id=99001)
    team = live.pro_team
    ingest._upsert_player(sport, "mock", rec, team, {}, ingest.Counts(), None)
    db.session.commit()
    rows = db.session.scalars(db.select(Athlete).where(Athlete.name == "Brand New")).all()
    assert len(rows) == 1 and rows[0].id == created.id and rows[0].provider == "mock" and rows[0].provider_id == 99001
    assert db.session.scalar(db.select(db.func.count(PlayerSeasonStat.id)).where(PlayerSeasonStat.athlete_id == created.id)) == 1


def _mk(sport, team, name, pid, provider="mock", positions="PG,SG"):
    a = Athlete(sport_id=sport.id, pro_team_id=team.id, name=name, first_name=name.split()[0], last_name=name.split()[-1], positions=positions,
                rank=1_000_000, provider=provider, provider_id=pid, active=True)
    db.session.add(a)
    db.session.flush()
    return a


def test_duplicate_players_are_merged_with_their_stats_and_aliases(world):
    from models.fantasy import GameStat, PlayerFantasyScore
    from fantaball.nba import dedupe
    p = MockNBAProvider(today=TODAY)
    ingest.job_teams_players(p)
    sport = db.session.scalar(db.select(Sport).where(Sport.code == "nba"))
    team = db.session.scalars(db.select(Athlete).where(Athlete.provider == "mock")).first().pro_team
    a = _mk(sport, team, "Dupe Person", 880001)
    b = _mk(sport, team, "Dupe Person", 9)                       # same player under a second provider id
    s = _mk(sport, team, "Dupe Person", 5, provider="seed", positions="SG")
    db.session.add(PlayerSeasonStat(athlete_id=s.id, season=2025, gp=70, gs=70, avg=dict(pts=20.0)))
    db.session.add(GameStat(athlete_id=b.id, pro_game_id=db.session.scalar(db.select(db.text("id")).select_from(db.text("pro_games")).limit(1)) or 1, day=1, stats=dict(pts=10)))
    db.session.commit()
    r = dedupe.merge_duplicate_players(sport)
    rows = db.session.scalars(db.select(Athlete).where(Athlete.name == "Dupe Person")).all()
    assert len(rows) == 1 and r["removed"] == 2
    keep = rows[0]
    assert db.session.scalar(db.select(db.func.count(PlayerSeasonStat.id)).where(PlayerSeasonStat.athlete_id == keep.id)) == 1
    assert db.session.scalar(db.select(db.func.count(GameStat.id)).where(GameStat.athlete_id == keep.id)) == 1
    assert set(keep.meta["alt_provider_ids"]) <= {880001, 9}                              # later syncs keep resolving to him
    again = dedupe.merge_duplicate_players(sport)
    assert again["removed"] == 0


def test_provider_alias_does_not_create_a_second_athlete(world):
    from dataclasses import replace
    p = MockNBAProvider(today=TODAY)
    ingest.job_teams_players(p)
    sport = db.session.scalar(db.select(Sport).where(Sport.code == "nba"))
    live = db.session.scalars(db.select(Athlete).where(Athlete.provider == "mock")).first()
    athletes = ingest.athlete_index(sport, "mock")
    rec = replace(p._players[0], first_name=live.first_name, last_name=live.last_name, provider_id=777001, team_provider_id=live.pro_team.provider_id)
    ingest._upsert_player(sport, "mock", rec, live.pro_team, athletes, ingest.Counts(), None)
    db.session.commit()
    assert db.session.scalar(db.select(db.func.count(Athlete.id)).where(Athlete.name == live.name)) == 1
    assert 777001 in ingest.athlete_index(sport, "mock")                                 # and the alias is remembered for the next sync


def test_nba_ids_give_players_a_headshot_url(world, tmp_path):
    from views.api_common import headshot_url
    p = MockNBAProvider(today=TODAY)
    ingest.job_teams_players(p)
    sport = db.session.scalar(db.select(Sport).where(Sport.code == "nba"))
    a = db.session.scalars(db.select(Athlete).where(Athlete.provider == "mock")).first()
    f = tmp_path / "ids.json"
    f.write_text(json.dumps(dict(source="t", ids={seed.norm_name(a.name): 4242})))
    assert headshot_url(a) is None                                   # unknown id: the page shows initials instead
    assert seed.apply_nba_ids(sport, f) == 1 and seed.apply_nba_ids(sport, f) == 0
    assert headshot_url(a) == "https://cdn.nba.com/headshots/nba/latest/1040x760/4242.png"
