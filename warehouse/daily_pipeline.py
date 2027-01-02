"""Daily incremental refresh: pick up newly finished matches and email a run report.

Meant to be run once a day (via Windows Task Scheduler) after overnight fixtures finish.
It is safe to run any time - only matches that are pending detail load (brand new fixtures,
or matches whose state just flipped to 'post') are actually fetched.

Steps:
1. Re-run discovery for the current (and, near a calendar-year boundary, previous) year for
   all 5 leagues - this picks up newly played fixtures and flips any match that just finished
   from state 'pre'/'in' to 'post' (which also resets loaded_details to FALSE for it).
2. Snapshot which matches are now pending detail load (this is the "what changed" list).
3. Load details for those pending matches.
4. Email a summary: per-match score + row counts (team stats / events / lineup rows written),
   so it can be cross-checked against the actual match.
"""

import logging
import smtplib
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.mime.text import MIMEText
from pathlib import Path

from db import get_connection
from discover_matches import discover
from discover_cup_matches import discover_cups
from export_team_stats import export as export_team_stats
from export_h2h import export as export_h2h
from leagues import discovery_years
from load_match_details import fetch_one, write_match_detail
from load_managers import load as load_managers
from notify import send_email

LOG_PATH = Path(__file__).resolve().parent / "daily_pipeline.log"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("daily_pipeline")


def get_pending_matches(conn) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT m.match_id, m.league_code, m.match_date, ht.name, at.name,
                   m.home_team_id, m.away_team_id, m.home_score, m.away_score, l.name
            FROM fact_match m
            JOIN dim_team ht ON ht.team_id = m.home_team_id
            JOIN dim_team at ON at.team_id = m.away_team_id
            JOIN dim_league l ON l.league_code = m.league_code
            WHERE m.loaded_details = FALSE AND m.state = 'post'
            ORDER BY m.match_date
            """
        )
        return cur.fetchall()


def run() -> str:
    started = datetime.now(timezone.utc)
    current_year = started.year
    years = sorted(set(discovery_years(current_year)) & {current_year - 1, current_year})

    log.info("discovering matches for years %s", years)
    discover(years=years)
    discover_cups(years=years)

    conn = get_connection()
    try:
        pending = get_pending_matches(conn)
        log.info("%d matches pending detail load", len(pending))

        meta_by_id = {m[0]: m for m in pending}
        results = []
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = {
                pool.submit(fetch_one, m[1], m[0]): m[0] for m in pending
            }
            for fut in as_completed(futures):
                match_id = futures[fut]
                (_, league_code, match_date, home, away, home_team_id, away_team_id,
                 home_score, away_score, league_name) = meta_by_id[match_id]
                try:
                    detail = fut.result()
                except Exception as exc:
                    log.warning("failed to fetch %s: %s", match_id, exc)
                    continue
                with conn.cursor() as cur:
                    write_match_detail(cur, detail)
                conn.commit()

                stats_by_team = {ts["team_id"]: ts for ts in detail["team_stats"]}
                home_stats = stats_by_team.get(home_team_id, {})
                away_stats = stats_by_team.get(away_team_id, {})

                results.append(
                    {
                        "match_id": match_id,
                        "league": league_name,
                        "date": match_date,
                        "home": home,
                        "away": away,
                        "home_score": home_score,
                        "away_score": away_score,
                        "home_corners": home_stats.get("corners"),
                        "away_corners": away_stats.get("corners"),
                        "home_shots_on_target": home_stats.get("shots_on_target"),
                        "away_shots_on_target": away_stats.get("shots_on_target"),
                        "home_fouls": home_stats.get("fouls_committed"),
                        "away_fouls": away_stats.get("fouls_committed"),
                        "team_stats_rows": len(detail["team_stats"]),
                        "event_rows": len(detail["events"]),
                        "lineup_rows": len(detail["lineups"]),
                    }
                )
                log.info("loaded %s %s vs %s", match_id, home, away)
        results.sort(key=lambda r: r["date"])
    finally:
        conn.close()

    log.info("refreshing manager tenure seed (if any local edits)")
    load_managers()

    log.info("exporting team stats JSON for the static frontend")
    export_team_stats()

    log.info("exporting head-to-head / venue history JSON for the static frontend")
    export_h2h()

    elapsed = (datetime.now(timezone.utc) - started).total_seconds()
    return build_report(results, elapsed), build_report_html(results, elapsed)


def _fmt(val) -> str:
    return "N/A" if val is None else str(val)


def build_report(results: list[dict], elapsed_seconds: float) -> str:
    lines = [
        f"Daily football warehouse refresh - {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        f"Runtime: {elapsed_seconds:.1f}s",
        f"Newly loaded matches: {len(results)}",
        "",
    ]
    if not results:
        lines.append("No new completed matches since the last run.")
    else:
        total_events = sum(r["event_rows"] for r in results)
        total_lineup = sum(r["lineup_rows"] for r in results)
        total_stats = sum(r["team_stats_rows"] for r in results)
        lines.append(
            f"Totals: {total_stats} team-stat rows, {total_events} event rows, {total_lineup} lineup rows"
        )
        lines.append("")
        lines.append("Matches processed (cross-check these against the real result):")
        for r in results:
            lines.append(
                f"  - [{r['match_id']}] {r['league']} {r['date']:%Y-%m-%d %H:%M} {r['home']} "
                f"{_fmt(r['home_score'])}-{_fmt(r['away_score'])} {r['away']} | "
                f"corners {_fmt(r['home_corners'])}-{_fmt(r['away_corners'])}, "
                f"shots on target {_fmt(r['home_shots_on_target'])}-{_fmt(r['away_shots_on_target'])}, "
                f"fouls {_fmt(r['home_fouls'])}-{_fmt(r['away_fouls'])} "
                f"({r['team_stats_rows']} team-stat rows, {r['event_rows']} events, {r['lineup_rows']} lineup rows)"
            )
    return "\n".join(lines)


def build_report_html(results: list[dict], elapsed_seconds: float) -> str:
    style = (
        "font-family:Arial,Helvetica,sans-serif;font-size:13px;border-collapse:collapse;width:100%"
    )
    th = "border:1px solid #ccc;padding:6px 8px;background:#f0f2f5;text-align:center"
    td = "border:1px solid #ccc;padding:6px 8px;text-align:center"
    td_left = "border:1px solid #ccc;padding:6px 8px;text-align:left"

    html = [
        "<div style='font-family:Arial,Helvetica,sans-serif'>",
        f"<h3>Daily football warehouse refresh - {datetime.now().strftime('%Y-%m-%d %H:%M')}</h3>",
        f"<p>Runtime: {elapsed_seconds:.1f}s &nbsp;|&nbsp; Newly loaded matches: {len(results)}</p>",
    ]
    if not results:
        html.append("<p>No new completed matches since the last run.</p>")
    else:
        total_events = sum(r["event_rows"] for r in results)
        total_lineup = sum(r["lineup_rows"] for r in results)
        total_stats = sum(r["team_stats_rows"] for r in results)
        html.append(
            f"<p>Totals: {total_stats} team-stat rows, {total_events} event rows, "
            f"{total_lineup} lineup rows</p>"
        )
        html.append(f"<table style=\"{style}\"><thead><tr>")
        for col in [
            "Match ID", "League", "Date (UTC)", "Home", "Away", "Score",
            "Corners (H-A)", "Shots on Target (H-A)", "Fouls (H-A)",
        ]:
            html.append(f"<th style=\"{th}\">{col}</th>")
        html.append("</tr></thead><tbody>")
        for r in results:
            html.append("<tr>")
            html.append(f"<td style=\"{td}\">{r['match_id']}</td>")
            html.append(f"<td style=\"{td}\">{r['league']}</td>")
            html.append(f"<td style=\"{td}\">{r['date']:%Y-%m-%d %H:%M}</td>")
            html.append(f"<td style=\"{td_left}\">{r['home']}</td>")
            html.append(f"<td style=\"{td_left}\">{r['away']}</td>")
            html.append(f"<td style=\"{td}\"><b>{_fmt(r['home_score'])}-{_fmt(r['away_score'])}</b></td>")
            html.append(f"<td style=\"{td}\">{_fmt(r['home_corners'])}-{_fmt(r['away_corners'])}</td>")
            html.append(
                f"<td style=\"{td}\">{_fmt(r['home_shots_on_target'])}-{_fmt(r['away_shots_on_target'])}</td>"
            )
            html.append(f"<td style=\"{td}\">{_fmt(r['home_fouls'])}-{_fmt(r['away_fouls'])}</td>")
            html.append("</tr>")
        html.append("</tbody></table>")
        html.append(
            "<p style='color:#666;font-size:12px'>Cross-check these scores/stats against the "
            "real match result. H-A = Home-Away.</p>"
        )
    html.append("</div>")
    return "\n".join(html)


def main() -> None:
    try:
        report, report_html = run()
        log.info("run succeeded")
        send_email(
            subject="[Football Warehouse] Daily refresh succeeded",
            body=report,
            html_body=report_html,
        )
    except Exception:
        tb = traceback.format_exc()
        log.error("run FAILED:\n%s", tb)
        try:
            send_email(
                subject="[Football Warehouse] Daily refresh FAILED",
                body=f"The daily pipeline run failed:\n\n{tb}",
            )
        except Exception as mail_exc:
            log.error("also failed to send failure email: %s", mail_exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
