"""Current injuries: who is hurt now and when they are expected back.

Source: ESPN's public injury report (no key, separate from the stats provider's request quota). Every daily sync replaces the
picture: players on the report get an injury window (injury_start .. injury_end = the expected return day), players who are no
longer on it are cleared, so a player who comes back is healthy again right after the next sync (and also automatically once
the sim day passes his expected return date).
"""
import json
import urllib.request
from datetime import date

from flask import current_app

from root import db
from models.fantasy import Athlete, ProTeam, Sport
from fantaball import timeline
from fantaball.nba.seed import norm_name

ESPN_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
MIN_ENTRIES_TO_CLEAR = 10          # a nearly empty answer is treated as an outage, never as "everyone is healthy"
DEFAULT_OUT_DAYS = 7
DEFAULT_DTD_DAYS = 2


def fetch_espn() -> list[dict]:
    req = urllib.request.Request(ESPN_URL, headers={"User-Agent": "FantaBall school project"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read().decode())
    out = []
    for team in data.get("injuries", []):
        for i in team.get("injuries", []):
            a = i.get("athlete") or {}
            d = i.get("details") or {}
            kind = " ".join(x for x in (d.get("side"), d.get("type")) if x).strip()
            out.append(dict(name=a.get("displayName") or "", team=team.get("displayName") or "", status=i.get("status") or "",
                            return_date=d.get("returnDate"), note=(kind + (f" ({d['detail']})" if d.get("detail") else "")).strip() or None,
                            comment=i.get("shortComment") or None))
    return out


def sync_injuries(sport: Sport, entries: list[dict] | None = None) -> str:
    """Apply the injury report to the athletes. Returns a short summary for the job log."""
    if entries is None:
        fetcher = current_app.config.get("NBA_INJURY_FETCHER") or fetch_espn
        entries = fetcher()
    today = timeline.today_day(sport)
    if today <= 0 or sport.season_start is None:
        return "season has not started - injuries not applied"
    teams = {t.id: f"{t.city} {t.name}".lower() for t in db.session.scalars(db.select(ProTeam).where(ProTeam.sport_id == sport.id))}
    by_name: dict[str, list[Athlete]] = {}
    for a in db.session.scalars(db.select(Athlete).where(Athlete.sport_id == sport.id)):
        by_name.setdefault(norm_name(a.name), []).append(a)
    seen: set[int] = set()
    unmatched = 0
    for e in entries:
        cands = by_name.get(norm_name(e["name"]), [])
        a = cands[0] if len(cands) == 1 else next((c for c in cands if teams.get(c.pro_team_id, "") == e["team"].lower()), None)
        if a is None:
            unmatched += 1
            continue
        out = e["status"].lower().startswith("out")
        ret = None
        if e.get("return_date"):
            try:
                ret = timeline.day_of(sport, date.fromisoformat(str(e["return_date"])[:10]))
            except ValueError:
                ret = None
        end = max(ret, today + 1) if ret else today + (DEFAULT_OUT_DAYS if out else DEFAULT_DTD_DAYS)
        if not out:
            end = min(end, today + 3)                    # "day to day" means a few days at most (keeps him DTD, not OUT)
        start = a.injury_start if (a.injury_start is not None and a.injury_end is not None and a.injury_end > today) else today
        note = e.get("note") or e.get("comment")                 # short ("Left Knee (Sprain)"); the long report text is only a fallback
        a.injury_start, a.injury_end, a.injury_note = start, max(end, start + 1), (note[:80] if note else None)
        seen.add(a.id)
    cleared = 0
    if len(entries) >= MIN_ENTRIES_TO_CLEAR:
        for a in db.session.scalars(db.select(Athlete).where(Athlete.sport_id == sport.id, Athlete.injury_start.is_not(None))):
            if a.id not in seen:
                a.injury_start = a.injury_end = a.injury_note = None
                cleared += 1
    db.session.commit()
    return f"{len(seen)} injured, {cleared} back to healthy, {unmatched} not matched to a player"
