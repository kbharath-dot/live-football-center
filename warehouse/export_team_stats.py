"""Export per-team season + last-5-match aggregate stats to a static JSON file consumed by the
(static, backend-less) frontend. This runs against the warehouse DB and is meant to be re-run
after every data refresh (see daily_pipeline.py) so the published JSON stays current.

Scope: for every (team_id, league_code) pair, using that league's CURRENT season only (the
max season_label present for that league_code), compute two aggregate buckets from
v_team_match_full (defined in schema.sql):
  - "season": every completed match this season in that league
  - "last5":  the 5 most recent completed matches this season in that league

Both buckets cover goals (incl. first/second-half split), corners, offsides, fouls, shots on
target, total shots, yellow cards, and possession.
"""

import json
from pathlib import Path

from db import get_connection

OUTPUT_PATH = Path(__file__).resolve().parent.parent / "static" / "data" / "team_stats.json"

QUERY = """
WITH current_season AS (
    SELECT league_code, max(season_label) AS season_label
    FROM fact_match
    GROUP BY league_code
),
team_matches AS (
    SELECT f.*
    FROM v_team_match_full f
    JOIN current_season cs ON cs.league_code = f.league_code AND cs.season_label = f.season_label
),
ranked AS (
    SELECT *, row_number() OVER (PARTITION BY team_id, league_code ORDER BY match_date DESC) AS rn
    FROM team_matches
)
SELECT team_id, league_code, 'season' AS scope,
    count(*) AS matches,
    avg(goals_for) AS avg_goals, sum(goals_for) AS total_goals,
    avg(first_half_goals) AS avg_first_half_goals, avg(second_half_goals) AS avg_second_half_goals,
    avg(corners) AS avg_corners, sum(corners) AS total_corners,
    avg(offsides) AS avg_offsides, sum(offsides) AS total_offsides,
    avg(fouls_committed) AS avg_fouls, sum(fouls_committed) AS total_fouls,
    avg(shots_on_target) AS avg_shots_on_target, sum(shots_on_target) AS total_shots_on_target,
    avg(total_shots) AS avg_total_shots, sum(total_shots) AS total_total_shots,
    avg(yellow_cards) AS avg_yellow_cards,
    avg(possession_pct) AS avg_possession
FROM team_matches
GROUP BY team_id, league_code

UNION ALL

SELECT team_id, league_code, 'last5' AS scope,
    count(*) AS matches,
    avg(goals_for) AS avg_goals, sum(goals_for) AS total_goals,
    avg(first_half_goals) AS avg_first_half_goals, avg(second_half_goals) AS avg_second_half_goals,
    avg(corners) AS avg_corners, sum(corners) AS total_corners,
    avg(offsides) AS avg_offsides, sum(offsides) AS total_offsides,
    avg(fouls_committed) AS avg_fouls, sum(fouls_committed) AS total_fouls,
    avg(shots_on_target) AS avg_shots_on_target, sum(shots_on_target) AS total_shots_on_target,
    avg(total_shots) AS avg_total_shots, sum(total_shots) AS total_total_shots,
    avg(yellow_cards) AS avg_yellow_cards,
    avg(possession_pct) AS avg_possession
FROM ranked
WHERE rn <= 5
GROUP BY team_id, league_code
"""

NUMERIC_FIELDS = [
    "avg_goals", "avg_first_half_goals", "avg_second_half_goals",
    "avg_corners", "avg_offsides", "avg_fouls", "avg_shots_on_target",
    "avg_total_shots", "avg_yellow_cards", "avg_possession",
]


def round2(value):
    return round(float(value), 2) if value is not None else None


def export() -> None:
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(QUERY)
            rows = cur.fetchall()
            columns = [d.name for d in cur.description]
    finally:
        conn.close()

    result: dict[str, dict] = {}
    for row in rows:
        rec = dict(zip(columns, row))
        key = f"{rec['team_id']}|{rec['league_code']}"
        scope = rec["scope"]
        bucket = {
            "matches": rec["matches"],
            "goals": {"avg": round2(rec["avg_goals"]), "total": rec["total_goals"]},
            "firstHalfGoals": {"avg": round2(rec["avg_first_half_goals"])},
            "secondHalfGoals": {"avg": round2(rec["avg_second_half_goals"])},
            "corners": {"avg": round2(rec["avg_corners"]), "total": rec["total_corners"]},
            "offsides": {"avg": round2(rec["avg_offsides"]), "total": rec["total_offsides"]},
            "fouls": {"avg": round2(rec["avg_fouls"]), "total": rec["total_fouls"]},
            "shotsOnTarget": {"avg": round2(rec["avg_shots_on_target"]), "total": rec["total_shots_on_target"]},
            "totalShots": {"avg": round2(rec["avg_total_shots"]), "total": rec["total_total_shots"]},
            "yellowCards": {"avg": round2(rec["avg_yellow_cards"])},
            "possession": {"avg": round2(rec["avg_possession"])},
        }
        result.setdefault(key, {})[scope] = bucket

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(result, separators=(",", ":")), encoding="utf-8")
    print(f"[export_team_stats] wrote {len(result)} team/league entries to {OUTPUT_PATH}")


if __name__ == "__main__":
    export()
