"""Command line tools:   python -m flask --app app nba --help

Every command is safe to run repeatedly (idempotent upserts) and records a DataSyncRun you can inspect with `nba status`.
"""
import sys
from datetime import date, timedelta

import click
from flask import current_app
from flask.cli import AppGroup

from root import db
from models.fantasy import DataSyncRun, ProTeam, Sport
from fantaball.errors import ApiError
from fantaball.nba import config as nba_config
from fantaball.nba import ingest
from fantaball.nba.provider import ProviderError

nba = AppGroup("nba", help="Real NBA data pipeline (Highlightly by default) and fantasy scoring.")


def _provider():
    try:
        p = nba_config.build_provider(current_app.config)
    except ProviderError as exc:
        click.echo(f"ERROR: {exc}", err=True)
        sys.exit(2)
    return p


def _show(run: DataSyncRun):
    colour = {"success": "green", "partial": "yellow", "blocked": "red", "failed": "red"}.get(run.status, None)
    click.secho(f"[{run.job_type}] {run.status.upper()}  inserted={run.inserted} updated={run.updated} skipped={run.skipped} "
                f"requests={run.requests_made}  {run.marker or ''}", fg=colour)
    if run.error:
        click.secho(f"    {run.error}", fg="red")
    return run.status in ("success",)


def _run(fn):
    try:
        return _show(fn())
    except ApiError as exc:
        click.secho(f"ERROR: {exc.message}", fg="red", err=True)
        return False


def _date(value):
    return date.fromisoformat(value) if value else None


@nba.command("status")
def status_cmd():
    """Show provider configuration, data counts and the last sync runs."""
    cfg = nba_config.provider_status(current_app.config)
    click.echo(f"provider: {cfg['provider']}  configured: {cfg['configured']}  rate limit: {cfg['requests_per_minute']}/min")
    if cfg["message"]:
        click.secho(cfg["message"], fg="yellow")
    sport = db.session.scalar(db.select(Sport).where(Sport.code == "nba"))
    if sport:
        click.echo(f"nba data source: {sport.data_source}  season: {sport.season}  season start (day 1): {sport.season_start}")
    for r in db.session.scalars(db.select(DataSyncRun).order_by(DataSyncRun.id.desc()).limit(8)):
        click.echo(f"#{r.id} {r.started_at:%Y-%m-%d %H:%M} {r.job_type:<14} {r.status:<8} +{r.inserted} ~{r.updated} ={r.skipped}  {r.error or ''}"[:200])


@nba.command("sync-teams")
def sync_teams_cmd():
    """Import / update NBA teams and current players."""
    sys.exit(0 if _run(lambda: ingest.job_teams_players(_provider())) else 1)


@nba.command("sync-games")
@click.option("--season", type=int, help="Whole season by start year (e.g. 2026). Needed once to anchor the season.")
@click.option("--start", help="First date YYYY-MM-DD")
@click.option("--end", help="Last date YYYY-MM-DD")
def sync_games_cmd(season, start, end):
    """Import the game schedule/results for a season or a date range."""
    if not (season or start):
        raise click.UsageError("Give --season, or --start/--end")
    sys.exit(0 if _run(lambda: ingest.job_schedule(_provider(), season=season, start=_date(start), end=_date(end))) else 1)


@nba.command("sync-stats")
@click.option("--date", "one_date", help="Re-import box scores for one date YYYY-MM-DD")
@click.option("--start", help="First date (re-imports the range)")
@click.option("--end", help="Last date")
def sync_stats_cmd(one_date, start, end):
    """Import box scores. With no options: only games whose stats are missing. With dates: re-import them."""
    dates = None
    if one_date:
        dates = [date.fromisoformat(one_date)]
    elif start:
        a, b = date.fromisoformat(start), date.fromisoformat(end or start)
        dates = [a + timedelta(days=i) for i in range((b - a).days + 1)]
    sys.exit(0 if _run(lambda: ingest.job_stats(_provider(), dates=dates)) else 1)


@nba.command("corrections")
@click.option("--days", type=int, default=None, help="Re-check games finished in the last N days (default: the provider's setting)")
def corrections_cmd(days):
    """Re-fetch recent box scores to pick up official statistic corrections."""
    sys.exit(0 if _run(lambda: ingest.job_corrections(_provider(), days=days)) else 1)


@nba.command("recalc")
def recalc_cmd():
    """Recalculate every stored fantasy score and league total from the imported statistics."""
    sys.exit(0 if _run(lambda: ingest.job_recalculate_scores(nba_config.provider_name(current_app.config))) else 1)


@nba.command("daily")
def daily_cmd():
    """The scheduled job: schedule window, missing box scores, corrections, fantasy scores, league scoring."""
    sys.exit(0 if _run(lambda: ingest.job_daily(_provider(), triggered_by="schedule")) else 1)


@nba.command("bootstrap")
@click.option("--season", type=int, help="Season start year (default: the current season)")
def bootstrap_cmd(season):
    """First-time import: teams + players, the full season schedule, then every available box score."""
    p = _provider()
    season = season or nba_config.current_season(current_app.config)
    ok = _run(lambda: ingest.job_teams_players(p)) and _run(lambda: ingest.job_schedule(p, season=season)) and _run(lambda: ingest.job_stats(p))
    sys.exit(0 if ok else 1)


@nba.command("load-seed")
@click.option("--file", "path", type=click.Path(exists=True, dir_okay=False), default=None, help="Seed JSON (default: the bundled 2025-26 per-game averages)")
def load_seed_cmd(path):
    """Load last season's hardcoded player stats (no API requests). Run after `npm run sync` has imported the teams."""
    from fantaball.nba import seed
    sport = ingest.ensure_sport(_provider())
    if not db.session.scalar(db.select(db.func.count(ProTeam.id)).where(ProTeam.sport_id == sport.id)):
        raise click.UsageError("No teams yet - run `npm run sync` (or `nba bootstrap`) first.")
    c = seed.load_seed(sport, path or seed.DEFAULT_FILE)
    click.echo(f"{c['players']} seed players: {c['matched']} matched existing, {c['created']} created, {c['stats']} stat rows added, {c['skipped_no_team']} skipped (team not found)")


@nba.command("dedupe-players")
def dedupe_cmd():
    """Merge players the provider reported under several ids, then re-apply the hardcoded last-season data (positions, ranks)."""
    from fantaball.nba import dedupe, seed
    sport = db.session.scalar(db.select(Sport).where(Sport.code == "nba"))
    if sport is None:
        raise click.UsageError("No NBA data yet.")
    r = dedupe.merge_duplicate_players(sport)
    c = seed.load_seed(sport)
    fixed = dedupe.repair_lineups(sport)
    click.echo(f"merged {r['groups']} duplicate groups ({r['removed']} extra rows removed); seed re-applied ({c['matched']} matched, {c['created']} created); {fixed} lineup(s) repaired")
    for line in r.get("repicked", []):
        click.echo("  draft: " + line)
    if r["skipped"]:
        click.secho("Left alone (would put one player on two teams of a league): " + ", ".join(r["skipped"]), fg="yellow")


@nba.command("backfill-league")
@click.option("--league", "league_id", type=int, required=True)
def backfill_league_cmd(league_id):
    """Add the points players earned earlier in the league's first week (for a league drafted before this feature existed)."""
    from models.fantasy import DailyScore, League
    from fantaball import draft as draft_svc, stats as stats_svc
    from fantaball.sports import SPORTS
    lg = db.session.get(League, league_id)
    if lg is None or lg.status != "active":
        raise click.UsageError("No active league with that id")
    if db.session.scalar(db.select(db.func.count(DailyScore.id)).where(DailyScore.league_id == lg.id)):
        raise click.UsageError("This league already has scored days - nothing to backfill")
    dpw = SPORTS[lg.sport.code]["days_per_week"]
    start, _ = stats_svc.week_bounds(lg.first_week or 1, dpw)
    lg.current_day = start - 1
    db.session.flush()
    last = draft_svc.replay_completed_days(lg, start, lg.first_week or 1)
    db.session.commit()
    click.echo(f"League {lg.name}: scored through day {last} (week {lg.first_week} starts on day {start}).")


@nba.command("injuries")
def injuries_cmd():
    """Refresh who is injured (and clear players who are back) from the public injury report. Uses no API quota."""
    from fantaball.nba import injuries
    sport = db.session.scalar(db.select(Sport).where(Sport.code == "nba"))
    if sport is None:
        raise click.UsageError("No NBA data yet.")
    click.echo(injuries.sync_injuries(sport))


@nba.command("purge-data")
@click.option("--yes", is_flag=True, help="Confirm deleting all imported NBA rows (only allowed while no league uses them)")
def purge_cmd(yes):
    """Delete imported NBA data (only allowed while no league uses it)."""
    sport = db.session.scalar(db.select(Sport).where(Sport.code == "nba"))
    if sport is None:
        click.echo("Nothing to purge.")
        return
    if not yes:
        raise click.UsageError("Add --yes to confirm")
    try:
        ingest.purge_sport_data(sport)
    except ApiError as exc:
        click.secho(f"ERROR: {exc.message}", fg="red", err=True)
        sys.exit(1)
    click.echo("Purged.")


@click.group("users", cls=AppGroup, help="Username + password accounts for multi-user mode.")
def users():
    pass


@users.command("create")
@click.option("--username", required=True)
@click.option("--email", default=None, help="Attach the account to an EXISTING manager (keeps their leagues), e.g. john.doe@example.com")
@click.password_option(confirmation_prompt=True, help="The password (prompted, never echoed)")
def users_create(username, email, password):
    """Create (or reset the password of) a login. With --email the account owns that existing manager's leagues."""
    from werkzeug.security import generate_password_hash
    from models.fantasy import Manager, UserAccount
    from fantaball import auth_session as sess
    username = sess.clean_username(username)
    password = sess.check_password(password)
    acct = db.session.scalar(db.select(UserAccount).where(UserAccount.username == username))
    if acct:
        acct.password_hash = generate_password_hash(password)
        db.session.commit()
        click.echo(f"Password reset for {username}.")
        return
    if email:
        mgr = db.session.scalar(db.select(Manager).where(Manager.email == email.strip().lower()))
        if mgr is None:
            raise click.UsageError(f"No existing manager with email {email}")
        if db.session.scalar(db.select(UserAccount.id).where(UserAccount.manager_id == mgr.id)):
            raise click.UsageError("That manager already has a login")
    else:
        mgr = Manager(email=sess.account_email(username), display_name=username)
        db.session.add(mgr)
        db.session.flush()
    db.session.add(UserAccount(manager_id=mgr.id, username=username, password_hash=generate_password_hash(password)))
    db.session.commit()
    click.echo(f"Account {username} created (manager {mgr.email}).")


def register(app):
    app.cli.add_command(users)
    app.cli.add_command(nba)
