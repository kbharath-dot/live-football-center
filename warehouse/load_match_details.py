"""Fetch per-match detail (/summary) for every discovered, completed match and load it:
team stats (corners/fouls/cards/possession/...), per-player events (goals/assists/cards),
and lineups/rosters.

Idempotent and resumable: only matches with loaded_details = FALSE are fetched. Safe to
interrupt and re-run. Fetching is parallelized (I/O bound); DB writes happen serially on the
main thread's connection.
"""

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from db import get_connection
from espn_client import fetch_json

SUMMARY_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{code}/summary?event={event_id}"

# ESPN key-event types worth keeping for player/team performance analysis.
# Flow markers (kickoff/halftime/end-of-match etc.) are skipped - no player/team attribution.
KEEP_EVENT_TYPES = {
    "goal",
    "own-goal",
    "penalty-kick-scored",
    "penalty-kick-missed",
    "yellow-card",
    "yellow-red-card",
    "red-card",
    "substitution",
}


def parse_summary(match_id: str, league_code: str, data: dict) -> dict:
    header = data.get("header") or {}
    comp = (header.get("competitions") or [{}])[0]
    game_info = data.get("gameInfo") or {}
    officials = game_info.get("officials") or []

    players: dict[str, dict] = {}
    teams: dict[str, dict] = {}
    team_stats_rows = []
    for team_box in (data.get("boxscore") or {}).get("teams") or []:
        team = team_box.get("team") or {}
        team_id = team.get("id")
        if not team_id:
            continue
        teams[team_id] = {"team_id": team_id, "name": team.get("displayName") or team.get("name") or "Unknown"}
        stats = {s.get("name"): s.get("displayValue") for s in (team_box.get("statistics") or [])}

        def num(key, cast=int):
            val = stats.get(key)
            if val in (None, ""):
                return None
            try:
                return cast(val)
            except ValueError:
                return None

        team_stats_rows.append(
            {
                "team_id": team_id,
                "home_away": team_box.get("homeAway"),
                "fouls_committed": num("foulsCommitted"),
                "yellow_cards": num("yellowCards"),
                "red_cards": num("redCards"),
                "offsides": num("offsides"),
                "corners": num("wonCorners"),
                "saves": num("saves"),
                "possession_pct": num("possessionPct", float),
                "total_shots": num("totalShots"),
                "shots_on_target": num("shotsOnTarget"),
                "total_passes": num("totalPasses"),
                "accurate_passes": num("accuratePasses"),
                "total_crosses": num("totalCrosses"),
                "accurate_crosses": num("accurateCrosses"),
                "total_tackles": num("totalTackles"),
                "interceptions": num("interceptions"),
                "total_clearance": num("totalClearance"),
            }
        )

    lineup_rows = []
    for roster_entry in data.get("rosters") or []:
        team = roster_entry.get("team") or {}
        team_id = team.get("id")
        if team_id:
            teams[team_id] = {"team_id": team_id, "name": team.get("displayName") or team.get("name") or "Unknown"}
        formation = roster_entry.get("formation") or ""
        for p in roster_entry.get("roster") or []:
            athlete = p.get("athlete") or {}
            pid = athlete.get("id")
            if not pid or not team_id:
                continue
            players[pid] = {
                "player_id": pid,
                "name": athlete.get("displayName") or athlete.get("shortName") or "Player",
                "short_name": athlete.get("shortName") or athlete.get("displayName") or "Player",
            }
            pos = p.get("position") or {}
            lineup_rows.append(
                {
                    "team_id": team_id,
                    "player_id": pid,
                    "position": pos.get("abbreviation") or pos.get("displayName") or "",
                    "jersey": p.get("jersey") or "",
                    "starter": bool(p.get("starter")),
                    "formation": formation,
                }
            )

    event_rows = []
    for ke in data.get("keyEvents") or []:
        ke_type = (ke.get("type") or {}).get("type") or ""
        if ke_type not in KEEP_EVENT_TYPES:
            continue
        participants = ke.get("participants") or []
        team = ke.get("team") or {}
        clock = ke.get("clock") or {}
        if team.get("id"):
            teams.setdefault(
                team["id"], {"team_id": team["id"], "name": team.get("displayName") or team.get("name") or "Unknown"}
            )

        primary_id = None
        secondary_id = None
        if participants:
            primary_athlete = participants[0].get("athlete") or {}
            primary_id = primary_athlete.get("id")
            if primary_id:
                players.setdefault(
                    primary_id,
                    {
                        "player_id": primary_id,
                        "name": primary_athlete.get("displayName") or "Player",
                        "short_name": primary_athlete.get("displayName") or "Player",
                    },
                )
        if len(participants) > 1:
            secondary_athlete = participants[1].get("athlete") or {}
            secondary_id = secondary_athlete.get("id")
            if secondary_id:
                players.setdefault(
                    secondary_id,
                    {
                        "player_id": secondary_id,
                        "name": secondary_athlete.get("displayName") or "Player",
                        "short_name": secondary_athlete.get("displayName") or "Player",
                    },
                )

        event_rows.append(
            {
                "team_id": team.get("id"),
                "event_type": ke_type,
                "period": (ke.get("period") or {}).get("number"),
                "minute_display": clock.get("displayValue") or "",
                "player_id": primary_id,
                "secondary_player_id": secondary_id,
                "text": ke.get("text") or "",
            }
        )

    return {
        "match_id": match_id,
        "venue": ((game_info.get("venue") or {}).get("fullName")),
        "attendance": game_info.get("attendance"),
        "referee": officials[0].get("fullName") if officials else None,
        "players": list(players.values()),
        "teams": list(teams.values()),
        "team_stats": team_stats_rows,
        "lineups": lineup_rows,
        "events": event_rows,
    }


def fetch_one(league_code: str, match_id: str) -> dict:
    url = SUMMARY_URL.format(code=league_code, event_id=match_id)
    data = fetch_json(url)
    return parse_summary(match_id, league_code, data)


def write_match_detail(cur, detail: dict) -> None:
    match_id = detail["match_id"]

    for p in detail["players"]:
        cur.execute(
            """
            INSERT INTO dim_player (player_id, name, short_name)
            VALUES (%s, %s, %s)
            ON CONFLICT (player_id) DO UPDATE SET name = EXCLUDED.name, short_name = EXCLUDED.short_name
            """,
            (p["player_id"], p["name"], p["short_name"]),
        )

    # Defensive: some cup/competition payloads reference a team in keyEvents that isn't one of
    # the two match competitors already upserted at discovery time (seen in early domestic-cup
    # rounds). Upsert anything we saw here too so event/lineup foreign keys never fail.
    for t in detail["teams"]:
        cur.execute(
            """
            INSERT INTO dim_team (team_id, name)
            VALUES (%s, %s)
            ON CONFLICT (team_id) DO NOTHING
            """,
            (t["team_id"], t["name"]),
        )

    for ts in detail["team_stats"]:
        cur.execute(
            """
            INSERT INTO fact_match_team_stats (
                match_id, team_id, home_away, fouls_committed, yellow_cards, red_cards,
                offsides, corners, saves, possession_pct, total_shots, shots_on_target,
                total_passes, accurate_passes, total_crosses, accurate_crosses,
                total_tackles, interceptions, total_clearance, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (match_id, team_id) DO UPDATE SET
                home_away = EXCLUDED.home_away,
                fouls_committed = EXCLUDED.fouls_committed,
                yellow_cards = EXCLUDED.yellow_cards,
                red_cards = EXCLUDED.red_cards,
                offsides = EXCLUDED.offsides,
                corners = EXCLUDED.corners,
                saves = EXCLUDED.saves,
                possession_pct = EXCLUDED.possession_pct,
                total_shots = EXCLUDED.total_shots,
                shots_on_target = EXCLUDED.shots_on_target,
                total_passes = EXCLUDED.total_passes,
                accurate_passes = EXCLUDED.accurate_passes,
                total_crosses = EXCLUDED.total_crosses,
                accurate_crosses = EXCLUDED.accurate_crosses,
                total_tackles = EXCLUDED.total_tackles,
                interceptions = EXCLUDED.interceptions,
                total_clearance = EXCLUDED.total_clearance,
                updated_at = now()
            """,
            (
                match_id, ts["team_id"], ts["home_away"], ts["fouls_committed"], ts["yellow_cards"],
                ts["red_cards"], ts["offsides"], ts["corners"], ts["saves"], ts["possession_pct"],
                ts["total_shots"], ts["shots_on_target"], ts["total_passes"], ts["accurate_passes"],
                ts["total_crosses"], ts["accurate_crosses"], ts["total_tackles"], ts["interceptions"],
                ts["total_clearance"],
            ),
        )

    cur.execute("DELETE FROM fact_match_lineup WHERE match_id = %s", (match_id,))
    for l in detail["lineups"]:
        cur.execute(
            """
            INSERT INTO fact_match_lineup (match_id, team_id, player_id, position, jersey, starter, formation, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (match_id, player_id) DO NOTHING
            """,
            (match_id, l["team_id"], l["player_id"], l["position"], l["jersey"], l["starter"], l["formation"]),
        )

    cur.execute("DELETE FROM fact_match_event WHERE match_id = %s", (match_id,))
    for e in detail["events"]:
        cur.execute(
            """
            INSERT INTO fact_match_event (match_id, team_id, event_type, period, minute_display, player_id, secondary_player_id, text, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now())
            """,
            (match_id, e["team_id"], e["event_type"], e["period"], e["minute_display"], e["player_id"], e["secondary_player_id"], e["text"]),
        )

    cur.execute(
        """
        UPDATE fact_match
        SET venue = COALESCE(%s, venue),
            attendance = %s,
            referee = %s,
            loaded_details = TRUE,
            updated_at = now()
        WHERE match_id = %s
        """,
        (detail["venue"], detail["attendance"], detail["referee"], match_id),
    )


def load_pending(limit: int | None = None, workers: int = 6) -> None:
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            query = """
                SELECT match_id, league_code FROM fact_match
                WHERE loaded_details = FALSE AND state = 'post'
                ORDER BY match_date
            """
            if limit:
                query += f" LIMIT {int(limit)}"
            cur.execute(query)
            pending = cur.fetchall()

        total = len(pending)
        print(f"[load_details] {total} matches pending")
        if total == 0:
            return

        done = 0
        failed = 0
        start = time.time()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(fetch_one, league_code, match_id): match_id
                for match_id, league_code in pending
            }
            for fut in as_completed(futures):
                match_id = futures[fut]
                try:
                    detail = fut.result()
                except Exception as exc:
                    failed += 1
                    print(f"[load_details] FAILED {match_id}: {exc}", file=sys.stderr)
                    continue
                with conn.cursor() as cur:
                    write_match_detail(cur, detail)
                conn.commit()
                done += 1
                if done % 100 == 0 or done == total:
                    elapsed = time.time() - start
                    rate = done / elapsed if elapsed else 0
                    print(f"[load_details] {done}/{total} loaded ({failed} failed) - {rate:.1f}/s")
    finally:
        conn.close()
    print(f"[load_details] complete: {done} loaded, {failed} failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    load_pending(limit=args.limit, workers=args.workers)
