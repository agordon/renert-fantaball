"""Merge duplicate players.

The data provider sometimes reports one real player under several ids (e.g. a box score id and a lineup id), and the
hardcoded last-season seed can add the same person again after an off-season trade. This module folds every such group into
ONE athlete: stats, rosters, draft picks and scores are re-pointed to him, the other ids are remembered as aliases
(meta["alt_provider_ids"]) so later syncs keep resolving to the same player, and the duplicate rows are deleted.
Safe to re-run; a group that would put one player on two teams of the same league is left alone and reported.
"""
from collections import defaultdict

from sqlalchemy import text
from sqlalchemy.orm.attributes import flag_modified

from root import db
from models.fantasy import Athlete, FantasyTeam, League, Sport
from fantaball.nba.seed import SEED_PROVIDER, norm_name

OWNERSHIP = ("roster_slots", "draft_picks")


def athlete_refs() -> list[tuple[str, str]]:
    """[(table, column)] for every foreign key that points at athletes.id (derived from the models, so new tables are covered)."""
    out = []
    for table in db.metadata.tables.values():
        for col in table.columns:
            if any(fk.column.table.name == "athletes" for fk in col.foreign_keys) and table.name != "athletes":
                out.append((table.name, col.name))
    return out


def _clusters(rows: list[Athlete]) -> list[list[Athlete]]:
    """Rows that are certainly the same person: live rows on the same pro team; seed rows join the only live cluster (or the one on his team)."""
    live = defaultdict(list)
    for a in rows:
        if a.provider != SEED_PROVIDER:
            live[a.pro_team_id].append(a)
    clusters = list(live.values())
    for s in (a for a in rows if a.provider == SEED_PROVIDER):
        target = clusters[0] if len(clusters) == 1 else next((c for c in clusters if c[0].pro_team_id == s.pro_team_id), None)
        if target is not None:
            target.append(s)
        else:
            clusters.append([s])
    return [c for c in clusters if len(c) > 1]


def _weight(a: Athlete, counts: dict) -> tuple:
    return (counts["own"].get(a.id, 0), a.provider != SEED_PROVIDER, counts["stats"].get(a.id, 0), -a.id)


def _repick_duplicate_draft_picks(cluster: list[Athlete], report: dict):
    """A draft that is still running may have picked the same person twice (once per duplicate row). The earliest pick stands;
    every later one is replaced by the best player still available, so nobody loses a turn and the draft order is untouched."""
    from fantaball import draft as draft_svc
    from models.fantasy import DraftPick, DraftSession
    ids = {a.id for a in cluster}
    picks = db.session.scalars(db.select(DraftPick).where(DraftPick.athlete_id.in_(ids)).order_by(DraftPick.session_id, DraftPick.overall)).all()
    by_session = defaultdict(list)
    for pk in picks:
        by_session[pk.session_id].append(pk)
    for sid, plist in by_session.items():
        session = db.session.get(DraftSession, sid)
        if len(plist) < 2 or session.status == "complete":
            continue
        league = db.session.get(League, session.league_id)
        for pk in plist[1:]:
            old = pk.athlete.name
            taken = draft_svc.drafted_ids(session) | ids
            pool = [a for a in draft_svc.available_athletes(league, session) if a.id not in taken]
            team = db.session.get(FantasyTeam, pk.team_id)
            new = draft_svc.bot_choose(league, session, team, pool)
            pk.athlete_id = new.id
            pk.auto = True
            report.setdefault("repicked", []).append(f"pick #{pk.overall}: {old} (second copy) -> {new.name}")
        db.session.flush()


def merge_duplicate_players(sport: Sport) -> dict:
    refs = athlete_refs()
    counts = {"own": defaultdict(int), "stats": defaultdict(int)}
    for tbl, col in refs:
        if tbl in OWNERSHIP or tbl == "game_stats":
            key = "own" if tbl in OWNERSHIP else "stats"
            for aid, n in db.session.execute(text(f"SELECT {col}, COUNT(*) FROM {tbl} GROUP BY {col}")):
                counts[key][aid] += n
    groups = defaultdict(list)
    for a in db.session.scalars(db.select(Athlete).where(Athlete.sport_id == sport.id)):
        groups[norm_name(a.name)].append(a)
    report = dict(groups=0, removed=0, skipped=[])
    for name, rows in groups.items():
        if len(rows) < 2:
            continue
        for cluster in _clusters(rows):
            keep = max(cluster, key=lambda a: _weight(a, counts))
            others = [a for a in cluster if a.id != keep.id]
            ids = [a.id for a in others]
            _repick_duplicate_draft_picks(cluster, report)
            conflict = False
            for tbl, col in refs:
                if tbl in OWNERSHIP and col == "athlete_id":
                    both = db.session.execute(text(f"SELECT COUNT(*) FROM {tbl} WHERE {col} IN ({','.join(map(str, ids + [keep.id]))}) "
                                                   f"GROUP BY {'league_id' if tbl == 'roster_slots' else 'session_id'} HAVING COUNT(*) > 1")).first()
                    conflict = conflict or both is not None
            if conflict:
                report["skipped"].append(keep.name)
                continue
            for dup in others:
                for tbl, col in refs:
                    db.session.execute(text(f"UPDATE OR IGNORE {tbl} SET {col} = :k WHERE {col} = :d"), {"k": keep.id, "d": dup.id})
                    db.session.execute(text(f"DELETE FROM {tbl} WHERE {col} = :d"), {"d": dup.id})     # rows that clashed with the kept player's own
                meta = dict(keep.meta or {})
                alts = set(meta.get("alt_provider_ids", []))
                if dup.provider != SEED_PROVIDER and dup.provider_id is not None:
                    alts.add(dup.provider_id)
                alts |= set((dup.meta or {}).get("alt_provider_ids", []))
                if alts:
                    meta["alt_provider_ids"] = sorted(alts)
                if dup.meta and dup.meta.get("bbref_id"):
                    meta["bbref_id"] = dup.meta["bbref_id"]
                keep.meta = meta
                flag_modified(keep, "meta")
                if keep.age is None:
                    keep.age = dup.age
                if not keep.positions:
                    keep.positions = dup.positions
                db.session.delete(dup)
                report["removed"] += 1
            report["groups"] += 1
            db.session.flush()
    db.session.commit()
    return report


def repair_lineups(sport: Sport) -> int:
    """After positions change, any lineup that is no longer legal is re-optimised. Returns the number of teams fixed."""
    from fantaball.lineups import auto_set_lineup, team_slots
    from fantaball.roster import RosterError, validate_lineup
    fixed = 0
    for league in db.session.scalars(db.select(League).where(League.sport_id == sport.id)):
        for team in db.session.scalars(db.select(FantasyTeam).where(FantasyTeam.league_id == league.id)):
            slots = team_slots(team.id)
            if not slots:
                continue
            try:
                validate_lineup(sport.code, league.roster_config, {s.athlete_id: s.slot for s in slots}, {s.athlete_id: s.athlete for s in slots}, league.current_day + 1)
            except RosterError:
                auto_set_lineup(league, team)
                fixed += 1
    db.session.commit()
    return fixed
