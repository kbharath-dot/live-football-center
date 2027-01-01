"""Orchestrate the full warehouse build: schema -> discover matches -> load match details.

Usage:
    python run_all.py                 # full run, all leagues/years
    python run_all.py --skip-discover # just (re)run the detail loader on pending matches
"""

import argparse

from db import apply_schema, ensure_database
from discover_matches import discover
from discover_cup_matches import discover_cups
from load_match_details import load_pending
from load_managers import load as load_managers


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-discover", action="store_true")
    parser.add_argument("--skip-details", action="store_true")
    parser.add_argument("--skip-managers", action="store_true")
    parser.add_argument("--detail-limit", type=int, default=None)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()

    print("[run_all] ensuring database + schema...")
    ensure_database()
    apply_schema()

    if not args.skip_discover:
        print("[run_all] discovering matches...")
        discover()
        print("[run_all] discovering cup/continental matches...")
        discover_cups()

    if not args.skip_details:
        print("[run_all] loading match details...")
        load_pending(limit=args.detail_limit, workers=args.workers)

    if not args.skip_managers:
        print("[run_all] loading manager tenure seed...")
        load_managers()

    print("[run_all] done.")


if __name__ == "__main__":
    main()
