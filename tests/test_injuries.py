"""Injury report: players show as injured, and the status goes away when they are back."""
from root import db
from models.fantasy import Athlete, Sport
from fantaball.nba import ingest, injuries
from tests.helpers import TODAY, full_import
from tests.mock_provider import MockNBAProvider


def entry(a, status="Out", ret=None, comment="Ankle sprain"):
    return dict(name=a.name, team=f"{a.pro_team.city} {a.pro_team.name}", status=status, return_date=ret, note="Ankle", comment=comment)


def test_injured_players_show_up_and_clear_when_they_return(world):
    full_import(MockNBAProvider(today=TODAY))
    sport = db.session.scalar(db.select(Sport).where(Sport.code == "nba"))
    players = db.session.scalars(db.select(Athlete).where(Athlete.provider == "mock").order_by(Athlete.id)).all()
    out, dtd, fine = players[0], players[1], players[2]
    from fantaball import timeline
    today = timeline.today_day(sport)
    report = [entry(out, "Out", "2099-01-01"), entry(dtd, "Day-To-Day")] + [entry(p) for p in players[3:15]]        # 14 entries: a real report
    msg = injuries.sync_injuries(sport, report)
    assert "injured" in msg
    assert out.injury_status(today + 1) == "OUT" and dtd.injury_status(today + 1) == "DTD" and fine.injury_status(today + 1) == "HEALTHY"
    assert out.injury_note == "Ankle"
    assert out.injury_status(1) == "OUT"                                          # a league still catching up on old days sees him as hurt now
    assert out.injury_status(10 ** 6) == "HEALTHY"                                 # past the expected return he is healthy again
    # next sync: `out` is no longer on the report -> healthy again; the others stay
    injuries.sync_injuries(sport, [entry(dtd, "Day-To-Day")] + [entry(p) for p in players[3:15]])
    db.session.refresh(out)
    assert out.injury_start is None and out.injury_note is None and out.injury_status(today + 1) == "HEALTHY"
    assert dtd.injury_status(today + 1) == "DTD"


def test_an_outage_or_tiny_answer_never_wipes_existing_injuries(world):
    full_import(MockNBAProvider(today=TODAY))
    sport = db.session.scalar(db.select(Sport).where(Sport.code == "nba"))
    players = db.session.scalars(db.select(Athlete).where(Athlete.provider == "mock").order_by(Athlete.id)).all()
    injuries.sync_injuries(sport, [entry(p) for p in players[:12]])
    assert players[0].injury_start is not None
    injuries.sync_injuries(sport, [])                                              # feed down / empty
    injuries.sync_injuries(sport, [entry(players[11])])                            # suspiciously short
    db.session.refresh(players[0])
    assert players[0].injury_start is not None


def test_daily_job_applies_the_injury_report_and_survives_an_outage(world, flask_app):
    p = MockNBAProvider(today=TODAY)
    full_import(p)
    players = db.session.scalars(db.select(Athlete).where(Athlete.provider == "mock").order_by(Athlete.id)).all()
    flask_app.config["NBA_INJURY_FETCHER"] = lambda: [entry(x) for x in players[:12]]
    try:
        run = ingest.job_daily(p)
        assert run.status in ("success", "partial") and any(s["name"] == "injuries" and s["status"] == "ok" for s in run.params["steps"])
        db.session.refresh(players[0])
        assert players[0].injury_start is not None
        def down():
            raise OSError("network down")
        flask_app.config["NBA_INJURY_FETCHER"] = down
        run = ingest.job_daily(p)
        assert run.status in ("success", "partial")                                 # the stats job itself is not failed by the side source
        db.session.refresh(players[0])
        assert players[0].injury_start is not None                                  # and nothing was cleared
    finally:
        flask_app.config.pop("NBA_INJURY_FETCHER", None)
