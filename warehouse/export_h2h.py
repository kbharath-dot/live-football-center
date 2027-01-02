"""Export head-to-head and venue match history to a static JSON file consumed by the
(static, backend-less) frontend, same pattern as export_team_stats.py.

Produces two maps, each bounded in size so the file stays small:
  - "pairs":  for every pair of teams that have met, their most recent meetings (any venue),
              most recent first. Used for "last N head-to-head" and, filtered client-side by
              venue, "last N head-to-head at this stadium".
  - "venues": for every venue, its most recent matches (any two teams), most recent first.
              Used for "last N results at this stadium" (any opponent), filtered client-side
              to the team whose stadium it is.

Team names are denormalized into each record so the frontend doesn't need a separate lookup.
"""

import json
from pathlib import Path

from db import get_connection
from leagues import season_label

OUTPUT_PATH = Path(__file__).resolve().parent.parent / "static" / "data" / "h2h.json"

# Generous caps: a pair within the same league meets ~2x/season, so 7 years of history is
# ~14-20 meetings; a team's own venue accumulates many more matches, but we only ever need the
# last 10, so a small buffer above that is plenty.
MAX_PER_PAIR = 40
MAX_PER_VENUE = 15

QUERY = """
SELECT
    m.match_id, m.league_code, m.match_date, m.venue,
    m.home_team_id, ht.name AS home_name,
    m.away_team_id, at.name AS away_name,
    m.home_score, m.away_score
FROM fact_match m
JOIN dim_team ht ON ht.team_id = m.home_team_id
JOIN dim_team at ON at.team_id = m.away_team_id
WHERE m.state = 'post' AND m.venue IS NOT NULL AND m.venue != ''
ORDER BY m.match_date DESC
"""


def export() -> None:
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(QUERY)
            rows = cur.fetchall()
            columns = [d.name for d in cur.description]
    finally:
        conn.close()

    pairs: dict[str, list] = {}
    venues: dict[str, list] = {}

    for row in rows:
        rec = dict(zip(columns, row))
        record = {
            "matchId": rec["match_id"],
            "date": rec["match_date"].isoformat(),
            "season": season_label(rec["match_date"]),
            "league": rec["league_code"],
            "venue": rec["venue"],
            "homeId": rec["home_team_id"],
            "homeName": rec["home_name"],
            "awayId": rec["away_team_id"],
            "awayName": rec["away_name"],
            "homeScore": rec["home_score"],
            "awayScore": rec["away_score"],
        }

        pair_key = "_".join(sorted([rec["home_team_id"], rec["away_team_id"]]))
        pair_list = pairs.setdefault(pair_key, [])
        if len(pair_list) < MAX_PER_PAIR:
            pair_list.append(record)

        venue_list = venues.setdefault(rec["venue"], [])
        if len(venue_list) < MAX_PER_VENUE:
            venue_list.append(record)

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(
        json.dumps({"pairs": pairs, "venues": venues}, separators=(",", ":")),
        encoding="utf-8",
    )
    print(
        f"[export_h2h] wrote {len(pairs)} team pairs, {len(venues)} venues to {OUTPUT_PATH}"
    )


if __name__ == "__main__":
    export()
