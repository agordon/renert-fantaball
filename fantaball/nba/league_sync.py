"""Connect imported real data to fantasy leagues: advance leagues over completed days and re-score after corrections."""
from root import db
from models.fantasy import DailyScore, League, ProGame, Sport
from fantaball import league_scoring, timeline
from fantaball.nba import scoring_service

POSTPONED_AFTER_DAYS = 3        # a game still 'scheduled' this long after its date is treated as postponed, not blocking


def completed_through_day(sport: Sport, from_day: int = 1) -> int:
    """Highest day D such that every counted game on days from_day..D is final with its box score imported (from_day - 1 if none).

    A league only needs the days it will actually score, so a league that started mid-season is not held back by older games
    whose box scores are still missing (`from_day` = the league's first unscored day).

    Days with no games count as complete once a later day has games (so the schedule is known to cover them).
    Today and the future are never scored; stale 'scheduled' games (postponed) do not block progress.
    """
    today_day = timeline.today_day(sport)
    if today_day <= 0:
        return 0
    rows = db.session.execute(db.select(ProGame.day, ProGame.status, ProGame.stats_synced_at, ProGame.game_date).where(
        ProGame.sport_id == sport.id, ProGame.postseason.is_(False), ProGame.day >= 1)).all()
    if not rows:
        return 0
    last_scheduled = max(r.day for r in rows)
    by_day: dict[int, bool] = {}
    for r in rows:
        postponed = r.status == "scheduled" and (timeline.today() - r.game_date).days >= POSTPONED_AFTER_DAYS
        ok = postponed or r.status in ("postponed", "cancelled") or (r.status == "final" and r.stats_synced_at is not None)
        by_day[r.day] = by_day.get(r.day, True) and ok
    done = from_day - 1
    for day in range(from_day, min(today_day, last_scheduled) + 1):
        if by_day.get(day, True):
            done = day
        else:
            break
    return done


def advance_leagues(sport: Sport) -> int:
    """Score every active league of this sport for each newly completed day. Returns days advanced (all leagues)."""
    advanced = 0
    for league in db.session.scalars(db.select(League).where(League.sport_id == sport.id, League.status == "active")):
        target = completed_through_day(sport, league.current_day + 1)
        while league.current_day < target and league.current_day < sport_season_days(league):
            league_scoring.advance_day(league)
            advanced += 1
    return advanced


def sport_season_days(league: League) -> int:
    from fantaball.sports import SPORTS
    return SPORTS[league.sport.code]["season_days"]


def rescore_leagues(sport: Sport, days: set[int] | None):
    """After stat corrections: refresh stored lineup points for already-scored days and recompute matchup totals.

    `days=None` re-checks every scored day. Finalized weeks are recalculated too (corrections can change history)."""
    for league in db.session.scalars(db.select(League).where(League.sport_id == sport.id, League.status == "active")):
        ruleset_id = league.scoring.ruleset_id
        if ruleset_id is None:
            continue
        scored = db.select(DailyScore.day).where(DailyScore.league_id == league.id).distinct()
        target_days = sorted(d for d in db.session.scalars(scored) if days is None or d in days)
        weeks = set()
        for day in target_days:
            pts = scoring_service.points_for_day(ruleset_id, day)
            for row in db.session.scalars(db.select(DailyScore).where(DailyScore.league_id == league.id, DailyScore.day == day)):
                new = round(pts.get(row.athlete_id, row.points), 2)
                if new != row.points:
                    row.points = new
                    weeks.add(league_scoring.week_of(league, day))
        weeks |= _add_late_lines(league, ruleset_id, [d for d in range(1, league.current_day + 1) if days is None or d in days])
        db.session.flush()
        for week in sorted(weeks):
            league_scoring.recompute_week(league, week)
        db.session.commit()


def _add_late_lines(league: League, ruleset_id: int, scored_days: list[int]) -> set[int]:
    """A box score that arrives AFTER its day was scored (a game first missed, then imported) still counts: rostered players with
    points but no lineup row for that day get one, in the slot they hold now. Only days the league actually scores (from its first week) are touched."""
    from models.fantasy import RosterSlot
    from fantaball import stats as stats_svc
    from fantaball.sports import SPORTS
    first_day = stats_svc.week_bounds(league.first_week or 1, SPORTS[league.sport.code]["days_per_week"])[0]
    roster = list(db.session.scalars(db.select(RosterSlot).where(RosterSlot.league_id == league.id)))
    weeks = set()
    for day in scored_days:
        if day < first_day:
            continue
        pts = scoring_service.points_for_day(ruleset_id, day)
        have = {(r.team_id, r.athlete_id) for r in db.session.execute(db.select(DailyScore.team_id, DailyScore.athlete_id).where(DailyScore.league_id == league.id, DailyScore.day == day))}
        for slot in roster:
            if slot.athlete_id in pts and (slot.team_id, slot.athlete_id) not in have:
                db.session.add(DailyScore(league_id=league.id, team_id=slot.team_id, athlete_id=slot.athlete_id, day=day, slot=slot.slot,
                                          points=pts[slot.athlete_id], counted=slot.slot not in ("BN", "IR")))
                weeks.add(league_scoring.week_of(league, day))
    return weeks
