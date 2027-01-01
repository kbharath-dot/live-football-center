"""Local Football Match Center server using ESPN's free public JSON endpoints."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

LEAGUES = [
    {"code": "uefa.champions", "name": "Champions League", "country": "Europe", "flag": "🏆"},
    {"code": "eng.1", "name": "Premier League", "country": "England", "flag": "🏴󠁧󠁢󠁥󠁮󠁧󠁿"},
    {"code": "ita.1", "name": "Serie A", "country": "Italy", "flag": "🇮🇹"},
    {"code": "esp.1", "name": "La Liga", "country": "Spain", "flag": "🇪🇸"},
    {"code": "por.1", "name": "Primeira Liga", "country": "Portugal", "flag": "🇵🇹"},
    {"code": "ger.1", "name": "Bundesliga", "country": "Germany", "flag": "🇩🇪"},
    {"code": "fra.1", "name": "Ligue 1", "country": "France", "flag": "🇫🇷"},
    {"code": "ned.1", "name": "Eredivisie", "country": "Netherlands", "flag": "🇳🇱"},
]
LEAGUE_MAP = {lg["code"]: lg for lg in LEAGUES}


def fetch_json(url: str, timeout: int = 10) -> dict:
    """Fetch and parse JSON from a URL with a browser-like User-Agent."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_event(ev: dict, league_info: dict) -> dict:
    """Normalize an ESPN scoreboard event into a clean match object."""
    comp = (ev.get("competitions") or [{}])[0]
    competitors = comp.get("competitors") or []
    home = next((c for c in competitors if c.get("homeAway") == "home"), {})
    away = next((c for c in competitors if c.get("homeAway") == "away"), {})

    status_obj = ev.get("status") or {}
    status_type = status_obj.get("type") or {}
    state = status_type.get("state", "pre")

    home_team = home.get("team") or {}
    away_team = away.get("team") or {}

    return {
        "id": ev.get("id"),
        "leagueCode": league_info["code"],
        "leagueName": league_info["name"],
        "leagueFlag": league_info["flag"],
        "date": ev.get("date"),
        "name": ev.get("name"),
        "venue": (comp.get("venue") or {}).get("fullName"),
        "state": state,  # 'pre', 'in', 'post'
        "statusDetail": status_type.get("shortDetail") or status_type.get("description") or "",
        "clock": status_obj.get("displayClock") or "",
        "home": {
            "id": home_team.get("id"),
            "name": home_team.get("shortDisplayName") or home_team.get("displayName") or "Home",
            "fullName": home_team.get("displayName") or "Home",
            "abbr": home_team.get("abbreviation") or "",
            "logo": home_team.get("logo") or "",
            "score": home.get("score") if state != "pre" else None,
            "winner": home.get("winner", False),
        },
        "away": {
            "id": away_team.get("id"),
            "name": away_team.get("shortDisplayName") or away_team.get("displayName") or "Away",
            "fullName": away_team.get("displayName") or "Away",
            "abbr": away_team.get("abbreviation") or "",
            "logo": away_team.get("logo") or "",
            "score": away.get("score") if state != "pre" else None,
            "winner": away.get("winner", False),
        },
    }


def fetch_league_matches(league_info: dict, dates: list[str]) -> dict:
    """Fetch scoreboard events across the target dates for one league."""
    code = league_info["code"]
    events_by_id: dict[str, dict] = {}
    errors: list[str] = []

    for d in dates:
        url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{code}/scoreboard?dates={d}&limit=100"
        try:
            data = fetch_json(url)
            for ev in data.get("events") or []:
                eid = ev.get("id")
                if eid and eid not in events_by_id:
                    events_by_id[eid] = parse_event(ev, league_info)
        except Exception as exc:
            errors.append(f"{code} ({d}): {exc}")

    return {"matches": list(events_by_id.values()), "errors": errors}


def get_all_matches() -> dict:
    """Fetch live and next-24h (plus today's) matches across all 5 configured leagues."""
    now_utc = datetime.now(timezone.utc)
    # Query yesterday (for late UTC/live spillover), today, and tomorrow to safely cover 24h in any timezone.
    dates = [
        (now_utc - timedelta(days=1)).strftime("%Y%m%d"),
        now_utc.strftime("%Y%m%d"),
        (now_utc + timedelta(days=1)).strftime("%Y%m%d"),
    ]

    all_matches: list[dict] = []
    errors: list[str] = []

    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(fetch_league_matches, lg, dates) for lg in LEAGUES]
        for fut in as_completed(futures):
            res = fut.result()
            all_matches.extend(res["matches"])
            errors.extend(res["errors"])

    # Keep live games, games within [-6h, +24h] of now so finished-today and next-24h are both covered.
    filtered: list[dict] = []
    for m in all_matches:
        if m["state"] == "in":
            filtered.append(m)
            continue
        try:
            kickoff = datetime.fromisoformat(m["date"].replace("Z", "+00:00"))
        except Exception:
            filtered.append(m)
            continue
        diff_hours = (kickoff - now_utc).total_seconds() / 3600.0
        if -12.0 <= diff_hours <= 24.0:
            filtered.append(m)

    state_rank = {"in": 0, "pre": 1, "post": 2}
    filtered.sort(key=lambda m: (state_rank.get(m["state"], 3), m.get("date") or ""))

    return {
        "fetchedAt": now_utc.isoformat(),
        "leagues": LEAGUES,
        "matches": filtered,
        "errors": errors,
    }


def parse_roster_team(roster_entry: dict) -> dict:
    """Normalize team lineup/roster data from ESPN summary."""
    team = roster_entry.get("team") or {}
    players_raw = roster_entry.get("roster") or []
    starters = []
    subs = []

    for p in players_raw:
        athlete = p.get("athlete") or {}
        pos = p.get("position") or {}
        player_obj = {
            "id": athlete.get("id"),
            "name": athlete.get("displayName") or athlete.get("shortName") or "Player",
            "shortName": athlete.get("shortName") or athlete.get("displayName") or "Player",
            "jersey": p.get("jersey") or "",
            "position": pos.get("abbreviation") or pos.get("displayName") or "",
            "starter": bool(p.get("starter")),
            "active": bool(p.get("active", True)),
            "subbedIn": bool(p.get("subbedIn")),
            "subbedOut": bool(p.get("subbedOut")),
        }
        if player_obj["starter"]:
            starters.append(player_obj)
        else:
            subs.append(player_obj)

    return {
        "homeAway": roster_entry.get("homeAway"),
        "teamId": team.get("id"),
        "teamName": team.get("displayName") or "",
        "logo": team.get("logo") or "",
        "formation": roster_entry.get("formation") or "",
        "starters": starters,
        "substitutes": subs,
        "lineupAvailable": len(starters) > 0,
    }


def get_match_summary(league_code: str, event_id: str) -> dict:
    """Fetch full match summary: lineups, team stats, and key events."""
    if league_code not in LEAGUE_MAP:
        raise ValueError(f"Unsupported league: {league_code}")

    url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{league_code}/summary?event={urllib.parse.quote(event_id)}"
    data = fetch_json(url)

    # Header / score / status
    header = data.get("header") or {}
    comp = (header.get("competitions") or [{}])[0]
    status_obj = comp.get("status") or {}
    status_type = status_obj.get("type") or {}
    state = status_type.get("state", "pre")

    competitors = {}
    for c in comp.get("competitors") or []:
        t = c.get("team") or {}
        competitors[c.get("homeAway")] = {
            "id": t.get("id"),
            "name": t.get("displayName") or t.get("shortDisplayName") or "",
            "abbr": t.get("abbreviation") or "",
            "logo": (t.get("logos") or [{}])[0].get("href") or t.get("logo") or "",
            "score": c.get("score") if state != "pre" else None,
        }

    # Lineups / Rosters
    rosters = [parse_roster_team(r) for r in (data.get("rosters") or [])]

    # Boxscore team stats
    stats_by_side = {"home": [], "away": []}
    for team_box in (data.get("boxscore") or {}).get("teams") or []:
        side = team_box.get("homeAway")
        if side in stats_by_side:
            stats_by_side[side] = [
                {
                    "name": s.get("name"),
                    "label": s.get("label") or s.get("name"),
                    "value": s.get("displayValue") or "0",
                }
                for s in (team_box.get("statistics") or [])
            ]

    # Pair home & away stats cleanly
    away_lookup = {s["name"]: s for s in stats_by_side["away"]}
    paired_stats = []
    for hs in stats_by_side["home"]:
        aws = away_lookup.get(hs["name"], {})
        paired_stats.append(
            {
                "name": hs["name"],
                "label": hs["label"],
                "home": hs["value"],
                "away": aws.get("value", "0"),
            }
        )

    # Key events (goals, cards, subs)
    events = []
    for ke in data.get("keyEvents") or []:
        ke_type = ke.get("type") or {}
        clock = ke.get("clock") or {}
        team = ke.get("team") or {}
        events.append(
            {
                "id": ke.get("id"),
                "type": ke_type.get("type") or "",
                "typeText": ke_type.get("text") or "",
                "text": ke.get("text") or "",
                "clock": clock.get("displayValue") or "",
                "period": (ke.get("period") or {}).get("number"),
                "scoringPlay": bool(ke.get("scoringPlay")),
                "teamId": team.get("id"),
            }
        )

    venue = ((data.get("gameInfo") or {}).get("venue") or {}).get("fullName")

    return {
        "fetchedAt": datetime.now(timezone.utc).isoformat(),
        "eventId": event_id,
        "leagueCode": league_code,
        "leagueName": LEAGUE_MAP[league_code]["name"],
        "date": comp.get("date"),
        "venue": venue,
        "state": state,
        "statusDetail": status_type.get("shortDetail") or status_type.get("description") or "",
        "clock": status_obj.get("displayClock") or "",
        "home": competitors.get("home", {}),
        "away": competitors.get("away", {}),
        "rosters": rosters,
        "stats": paired_stats,
        "keyEvents": events,
    }


class MatchCenterHandler(SimpleHTTPRequestHandler):
    """Serve static frontend assets and JSON API endpoints."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/matches":
            try:
                self.send_json(get_all_matches())
            except Exception as exc:
                self.send_json({"error": str(exc)}, status=500)
            return

        if parsed.path == "/api/match":
            qs = urllib.parse.parse_qs(parsed.query)
            league = (qs.get("league") or [""])[0]
            event_id = (qs.get("event") or [""])[0]
            if not league or not event_id:
                self.send_json({"error": "Missing league or event parameter"}, status=400)
                return
            try:
                self.send_json(get_match_summary(league, event_id))
            except urllib.error.HTTPError as exc:
                self.send_json({"error": f"Upstream HTTP {exc.code}"}, status=502)
            except Exception as exc:
                self.send_json({"error": str(exc)}, status=500)
            return

        if parsed.path == "/":
            self.path = "/index.html"
        super().do_GET()

    def log_message(self, format: str, *args) -> None:
        # Keep console output clean and readable
        sys.stdout.write(f"[server] {self.address_string()} - {format % args}\n")


def main() -> None:
    port = int(os.environ.get("PORT", 8765))
    if len(sys.argv) > 1:
        port = int(sys.argv[1])
    host = "0.0.0.0" if "PORT" in os.environ else "127.0.0.1"
    server = ThreadingHTTPServer((host, port), MatchCenterHandler)
    print(f"Live Football Match Center running at http://{host}:{port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        server.server_close()


if __name__ == "__main__":
    main()
