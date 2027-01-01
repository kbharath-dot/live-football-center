"""Discover all matches for the configured leagues since 2020 and stage them in fact_match.

Uses ESPN's scoreboard endpoint with a year-only `dates=YYYY` param, which returns every match
for that league in that calendar year in a single call (date *ranges* are rejected by the API;
only single-day or single-year values work). This keeps discovery to ~(leagues x years) calls
instead of iterating every calendar day.
"""

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from db import get_connection
from espn_client import fetch_json
from leagues import LEAGUES, discovery_years, season_label

SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{code}/scoreboard?dates={year}&limit=1000"


def upsert_team(cur, team: dict) -> None:
    if not team or not team.get("id"):
        return
    cur.execute(
        """
        INSERT INTO dim_team (team_id, name, short_name, abbr, logo_url)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (team_id) DO UPDATE SET
            name = EXCLUDED.name,
            short_name = EXCLUDED.short_name,
            abbr = EXCLUDED.abbr,
            logo_url = EXCLUDED.logo_url
        """,
        (
            team.get("id"),
            team.get("displayName") or team.get("shortDisplayName") or "",
            team.get("shortDisplayName") or team.get("displayName") or "",
            team.get("abbreviation") or "",
            team.get("logo") or "",
        ),
    )


def upsert_match_stub(cur, ev: dict, league_code: str) -> None:
    comp = (ev.get("competitions") or [{}])[0]
    competitors = comp.get("competitors") or []
    home = next((c for c in competitors if c.get("homeAway") == "home"), {})
    away = next((c for c in competitors if c.get("homeAway") == "away"), {})
    home_team = home.get("team") or {}
    away_team = away.get("team") or {}
    if not home_team.get("id") or not away_team.get("id"):
        return

    upsert_team(cur, home_team)
    upsert_team(cur, away_team)

    status_obj = ev.get("status") or {}
    status_type = status_obj.get("type") or {}
    state = status_type.get("state", "pre")

    date_str = ev.get("date")
    try:
        match_dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
    except Exception:
        return

    cur.execute(
        """
        INSERT INTO fact_match (
            match_id, league_code, season_label, match_date, venue,
            home_team_id, away_team_id, home_score, away_score,
            state, status_detail, loaded_details, updated_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, FALSE, now())
        ON CONFLICT (match_id) DO UPDATE SET
            season_label = EXCLUDED.season_label,
            match_date = EXCLUDED.match_date,
            venue = EXCLUDED.venue,
            home_score = EXCLUDED.home_score,
            away_score = EXCLUDED.away_score,
            state = EXCLUDED.state,
            status_detail = EXCLUDED.status_detail,
            loaded_details = CASE
                WHEN fact_match.state IS DISTINCT FROM EXCLUDED.state THEN FALSE
                ELSE fact_match.loaded_details
            END,
            updated_at = now()
        """,
        (
            ev.get("id"),
            league_code,
            season_label(match_dt),
            match_dt,
            (comp.get("venue") or {}).get("fullName"),
            home_team.get("id"),
            away_team.get("id"),
            home.get("score"),
            away.get("score"),
            state,
            status_type.get("shortDetail") or status_type.get("description") or "",
        ),
    )


def discover(years: list[int] | None = None, league_codes: list[str] | None = None) -> None:
    current_year = datetime.now(timezone.utc).year
    years = years or discovery_years(current_year)
    leagues = [lg for lg in LEAGUES if not league_codes or lg["code"] in league_codes]

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            for lg in leagues:
                cur.execute(
                    """
                    INSERT INTO dim_league (league_code, name, country)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (league_code) DO UPDATE SET name = EXCLUDED.name, country = EXCLUDED.country
                    """,
                    (lg["code"], lg["name"], lg["country"]),
                )
        conn.commit()

        jobs = [(lg, year) for lg in leagues for year in years]
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {
                pool.submit(fetch_json, SCOREBOARD_URL.format(code=lg["code"], year=year)): (lg, year)
                for lg, year in jobs
            }
            for fut in as_completed(futures):
                lg, year = futures[fut]
                try:
                    data = fut.result()
                except Exception as exc:
                    print(f"[discover] FAILED {lg['code']} {year}: {exc}", file=sys.stderr)
                    continue
                events = data.get("events") or []
                with conn.cursor() as cur:
                    for ev in events:
                        upsert_match_stub(cur, ev, lg["code"])
                conn.commit()
                print(f"[discover] {lg['code']} {year}: {len(events)} matches")
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--years", type=int, nargs="*", default=None)
    parser.add_argument("--leagues", type=str, nargs="*", default=None)
    args = parser.parse_args()
    discover(years=args.years, league_codes=args.leagues)
