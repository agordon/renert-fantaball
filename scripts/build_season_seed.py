"""Build fantaball/nba/seed/nba_2025_26.json from a saved Basketball-Reference "per game" page.

Usage:  python3 scripts/build_season_seed.py <saved NBA_2026_per_game.html> [out.json]
        python3 scripts/build_season_seed.py --positions <saved NBA_2027_per_game.html> [out.json]    (current season: positions only,
        which fixes rookies and returning players who have no last-season line)
The page is fetched once by hand (be polite: one request, no crawling); the resulting JSON is committed, so the app
never needs the network for last season's numbers. Regular season only. Multi-team players use the combined (2TM/3TM) line
and their most recent team.
"""
import html, json, re, sys
from datetime import date

FIELDS = {"games": "gp", "games_started": "gs", "mp_per_g": "min", "fg_per_g": "fgm", "fga_per_g": "fga", "fg3_per_g": "fg3m", "fg3a_per_g": "fg3a",
          "ft_per_g": "ftm", "fta_per_g": "fta", "orb_per_g": "oreb", "drb_per_g": "dreb", "trb_per_g": "reb", "ast_per_g": "ast", "stl_per_g": "stl",
          "blk_per_g": "blk", "tov_per_g": "tov", "pf_per_g": "pf", "pts_per_g": "pts"}
cell = re.compile(r'<(?:th|td)[^>]*data-stat="([^"]+)"[^>]*>(.*?)</(?:th|td)>', re.S)


def text(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def main(src, out, positions_only=False):
    page = open(src, encoding="utf-8", errors="replace").read()
    start = page.index('id="per_game_stats"')
    body = page[page.index("<tbody>", start):page.index("</tbody>", start)]
    players, order = {}, []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S):
        c = {k: text(v) for k, v in cell.findall(row)}
        if "name_display" not in c:
            continue
        m = re.search(r'data-append-csv="([^"]+)"', row)
        if not m:                                  # the "League Average" footer row
            continue
        bid = m.group(1)
        team = c.get("team_name_abbr", "")
        rec = players.get(bid)
        if rec is None:
            rec = players[bid] = dict(bbref_id=bid, name=c["name_display"], age=int(c["age"]) if c.get("age") else None, pos=c.get("pos", ""), team=None, _total=False)
            order.append(bid)
        if re.fullmatch(r"\dTM", team):         # combined line for a player traded mid-season: use its numbers
            rec["_total"] = True
            rec["stats"] = {v: float(c[k]) if c.get(k) not in (None, "") else None for k, v in FIELDS.items()}
        else:
            rec["team"], rec["pos"] = team, c.get("pos", rec["pos"])         # last team row = most recent team
            if not rec["_total"]:
                rec["stats"] = {v: float(c[k]) if c.get(k) not in (None, "") else None for k, v in FIELDS.items()}
    result = [{k: v for k, v in players[b].items() if k != "_total"} for b in order]
    for r in result:
        for k in ("gp", "gs"):
            if r["stats"][k] is not None:
                r["stats"][k] = int(r["stats"][k])
    if positions_only:
        result = [dict(bbref_id=r["bbref_id"], name=r["name"], pos=r["pos"], team=r["team"]) for r in result]
        meta = dict(season=2026, label="2026-27 positions", source="Basketball-Reference.com per-game table (NBA_2027), positions only")
    else:
        meta = dict(season=2025, label="2025-26 regular season", source="Basketball-Reference.com per-game table (NBA_2026)")
    json.dump(dict(**meta, players=result),
              open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=0, separators=(",", ":"))
    print(f"{len(result)} players -> {out}")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--positions"]
    pos = "--positions" in sys.argv
    main(args[0], args[1] if len(args) > 1 else ("fantaball/nba/seed/nba_2026_27_positions.json" if pos else "fantaball/nba/seed/nba_2025_26.json"), pos)
