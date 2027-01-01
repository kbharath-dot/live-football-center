"""Discover cup/continental matches (Champions League, FA Cup, etc.) for clubs we already
track, without pulling in every match of every other club in those competitions.

A match is kept if at least one of the two teams already exists in dim_team (i.e. has played
in one of the 5 tracked domestic leagues since 2020). The opponent (even if e.g. PSG, which
isn't one of our tracked clubs) is still added to dim_team so the match can be stored with
valid foreign keys - but we don't go on to pull PSG's own full history from this.
"""

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from db import get_connection
from discover_matches import upsert_match_stub
from espn_client import fetch_json
from extra_competitions import EXTRA_COMPETITIONS
from leagues import discovery_years

SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{code}/scoreboard?dates={year}&limit=1000"


def get_known_team_ids(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT team_id FROM dim_team")
        return {row[0] for row in cur.fetchall()}


def event_team_ids(ev: dict) -> tuple[str | None, str | None]:
    comp = (ev.get("competitions") or [{}])[0]
    competitors = comp.get("competitors") or []
    home = next((c for c in competitors if c.get("homeAway") == "home"), {})
    away = next((c for c in competitors if c.get("homeAway") == "away"), {})
    return (home.get("team") or {}).get("id"), (away.get("team") or {}).get("id")


def discover_cups(years: list[int] | None = None, competitions: list[dict] | None = None) -> None:
    current_year = datetime.now(timezone.utc).year
    years = years or discovery_years(current_year)
    competitions = competitions or EXTRA_COMPETITIONS

    conn = get_connection()
    try:
        known_team_ids = get_known_team_ids(conn)
        print(f"[discover_cups] {len(known_team_ids)} known team ids loaded")

        with conn.cursor() as cur:
            for comp in competitions:
                cur.execute(
                    """
                    INSERT INTO dim_league (league_code, name, country)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (league_code) DO UPDATE SET name = EXCLUDED.name, country = EXCLUDED.country
                    """,
                    (comp["code"], comp["name"], comp["country"]),
                )
        conn.commit()

        jobs = [(comp, year) for comp in competitions for year in years]
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {
                pool.submit(fetch_json, SCOREBOARD_URL.format(code=comp["code"], year=year)): (comp, year)
                for comp, year in jobs
            }
            for fut in as_completed(futures):
                comp, year = futures[fut]
                try:
                    data = fut.result()
                except Exception as exc:
                    print(f"[discover_cups] FAILED {comp['code']} {year}: {exc}", file=sys.stderr)
                    continue
                events = data.get("events") or []
                kept = 0
                with conn.cursor() as cur:
                    for ev in events:
                        home_id, away_id = event_team_ids(ev)
                        if not home_id or not away_id:
                            continue
                        if home_id not in known_team_ids and away_id not in known_team_ids:
                            continue
                        upsert_match_stub(cur, ev, comp["code"])
                        kept += 1
                conn.commit()
                if kept:
                    print(f"[discover_cups] {comp['code']} {year}: {kept}/{len(events)} matches kept")
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--years", type=int, nargs="*", default=None)
    args = parser.parse_args()
    discover_cups(years=args.years)
