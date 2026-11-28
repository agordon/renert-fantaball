"""Hardcoded previous-season data: every player's per-game averages for the last completed season.

The numbers live in fantaball/nba/seed/nba_2025_26.json (built by scripts/build_season_seed.py from real published
statistics, never typed in by hand). Loading is idempotent. Players already known from the live provider are matched by
name and only get their last-season stats attached; unknown players are created (provider "seed") and are adopted by the
live provider's record, with no duplicate, the first time he shows up in a box score. The live sync keeps owning the
current season.
"""
import json
import re
import unicodedata
import zlib
from pathlib import Path

from root import db
from models.fantasy import Athlete, PlayerSeasonStat, ProTeam, Sport, utcnow

SEED_PROVIDER = "seed"
DEFAULT_FILE = Path(__file__).parent / "seed" / "nba_2025_26.json"
POSITIONS_FILE = Path(__file__).parent / "seed" / "nba_2026_27_positions.json"
PERSON_IDS_FILE = Path(__file__).parent / "seed" / "nba_person_ids.json"
# Basketball-Reference abbreviation -> the abbreviation the live provider uses
TEAM_ALIASES = {"BRK": "BKN", "CHO": "CHA", "GSW": "GS", "NOP": "NO", "NYK": "NY", "PHO": "PHX", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}
_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}
NAME_ALIASES = {"ron holland": "ronald holland"}        # the published name differs from the provider's spelling


def norm_name(name: str) -> str:
    """'Luka Dončić' / 'Luka Doncic' / 'Gary Trent Jr.' -> comparable keys."""
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    words = [w for w in re.sub(r"[^a-z0-9 ]", "", s.replace("-", " ")).split() if w not in _SUFFIXES]
    key = " ".join(words)
    return NAME_ALIASES.get(key, key)


def adopt_seed_athlete(sport: Sport, name: str, provider_name: str, provider_id: int, team_id: int | None = None) -> Athlete | None:
    """A live-provider player who is already known becomes that same Athlete (his stats stay attached; no duplicate row).

    * known only from the seed -> the seed row takes the live provider's id (any team: he may have been traded);
    * the provider reports the same person under a second id (same name, same pro team) -> the new id is remembered as an alias.
    """
    key = norm_name(name)
    same_name = [a for a in db.session.scalars(db.select(Athlete).where(Athlete.sport_id == sport.id)) if norm_name(a.name) == key]
    for a in same_name:
        if a.provider == SEED_PROVIDER:
            a.provider, a.provider_id = provider_name, provider_id
            return a
    for a in same_name:
        if team_id is not None and a.pro_team_id == team_id:
            alts = set((a.meta or {}).get("alt_provider_ids", []))
            alts.add(provider_id)
            a.meta = {**(a.meta or {}), "alt_provider_ids": sorted(alts)}
            return a
    return None


def load_seed(sport: Sport, path: Path | str = DEFAULT_FILE) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    season, source = int(data["season"]), data.get("source")
    teams = {t.abbr: t for t in db.session.scalars(db.select(ProTeam).where(ProTeam.sport_id == sport.id))}
    by_name: dict[str, list[Athlete]] = {}
    for a in db.session.scalars(db.select(Athlete).where(Athlete.sport_id == sport.id)):
        by_name.setdefault(norm_name(a.name), []).append(a)
    existing = {s.athlete_id: s for s in db.session.scalars(
        db.select(PlayerSeasonStat).where(PlayerSeasonStat.season == season, PlayerSeasonStat.athlete_id.in_(db.select(Athlete.id).where(Athlete.sport_id == sport.id))))}
    counts = dict(players=len(data["players"]), matched=0, created=0, stats=0, skipped_no_team=0)
    now = utcnow()
    for rec in data["players"]:
        team = teams.get(TEAM_ALIASES.get(rec["team"], rec["team"]))
        cands = by_name.get(norm_name(rec["name"]), [])
        athlete = cands[0] if len(cands) == 1 else next((c for c in cands if team and c.pro_team_id == team.id), None)
        if athlete is not None:
            counts["matched"] += 1
            if athlete.age is None:
                athlete.age = rec.get("age")
            athlete.positions = rec["pos"]             # the published position is more reliable than the provider's lineup letter (G / F / C)
        else:
            if team is None:
                counts["skipped_no_team"] += 1
                continue
            first, _, last = rec["name"].partition(" ")
            athlete = Athlete(sport_id=sport.id, pro_team_id=team.id, name=rec["name"], first_name=first, last_name=last, positions=rec["pos"], age=rec.get("age"),
                              rank=1_000_000, provider=SEED_PROVIDER, provider_id=zlib.crc32(rec["bbref_id"].encode()), meta={"bbref_id": rec["bbref_id"]},
                              active=True, synced_at=now)
            db.session.add(athlete)
            db.session.flush()
            by_name.setdefault(norm_name(athlete.name), []).append(athlete)
            counts["created"] += 1
        stats = dict(rec["stats"])
        row = existing.get(athlete.id)
        if row is None:
            db.session.add(PlayerSeasonStat(athlete_id=athlete.id, season=season, gp=stats.pop("gp", None), gs=stats.pop("gs", None), avg=stats, source=source))
            counts["stats"] += 1
        else:
            row.gp, row.gs, row.avg, row.source = stats.pop("gp", None), stats.pop("gs", None), stats, source
    db.session.commit()
    counts["positions"] = apply_positions(sport, teams)
    counts["photos"] = apply_nba_ids(sport)
    from fantaball.nba.ingest import recompute_ranks
    recompute_ranks(sport)
    return counts


def apply_positions(sport: Sport, teams: dict | None = None, path: Path | str = POSITIONS_FILE) -> int:
    """Current-season positions (published, one per player) override the provider's lineup letters (G / F / C), which are only a guess."""
    if not Path(path).exists():
        return 0
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    teams = teams or {t.abbr: t for t in db.session.scalars(db.select(ProTeam).where(ProTeam.sport_id == sport.id))}
    by_name: dict[str, list[Athlete]] = {}
    for a in db.session.scalars(db.select(Athlete).where(Athlete.sport_id == sport.id)):
        by_name.setdefault(norm_name(a.name), []).append(a)
    changed = 0
    known = set()
    for rec in data["players"]:
        known.add(norm_name(rec["name"]))
        cands = by_name.get(norm_name(rec["name"]), [])
        team = teams.get(TEAM_ALIASES.get(rec["team"], rec["team"]))
        a = cands[0] if len(cands) == 1 else next((c for c in cands if team and c.pro_team_id == team.id), None)
        if a is not None and rec.get("pos") and a.positions != rec["pos"]:
            a.positions = rec["pos"]
            changed += 1
    # A player with no published position, no season line, no games and no owner has an UNVERIFIED (guessed) position: keep him out of the draft pool.
    from sqlalchemy import text
    used = {r[0] for r in db.session.execute(text("SELECT athlete_id FROM player_season_stats UNION SELECT athlete_id FROM game_stats UNION SELECT athlete_id FROM roster_slots UNION SELECT athlete_id FROM draft_picks"))}
    for name, cands in by_name.items():
        for a in cands:
            if name not in known and a.id not in used and a.positions:
                a.positions = ""
                changed += 1
    db.session.commit()
    return changed


def apply_nba_ids(sport: Sport, path: Path | str = PERSON_IDS_FILE) -> int:
    """Remember each player's NBA.com person id (meta["nba_id"]); the app builds his headshot URL from it. Players with no match simply get no photo."""
    if not Path(path).exists():
        return 0
    ids = json.loads(Path(path).read_text(encoding="utf-8"))["ids"]
    n = 0
    for a in db.session.scalars(db.select(Athlete).where(Athlete.sport_id == sport.id)):
        nid = ids.get(norm_name(a.name))
        if nid and (a.meta or {}).get("nba_id") != nid:
            a.meta = {**(a.meta or {}), "nba_id": nid}
            n += 1
    db.session.commit()
    return n
