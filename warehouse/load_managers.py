"""Load hand-curated manager tenure data from manager_tenure_seed.csv into the warehouse.

CSV columns: team_id,team_name,manager_name,start_date,end_date,source
- team_id: ESPN team id (must already exist in dim_team - run discover_matches.py first).
- end_date: blank if the manager is still in charge.
- source: free-text provenance note (e.g. a Wikipedia URL or "club official site").

This is a best-effort/partial reference table (see warehouse/README.md) - managers are not
exposed anywhere in ESPN's free match data, so this table is maintained separately from the
match/team/player ETL and can be extended at any time without touching the rest of the schema.
"""

import argparse
import csv
from pathlib import Path

from db import get_connection

DEFAULT_CSV = Path(__file__).resolve().parent / "manager_tenure_seed.csv"


def load(csv_path: Path = DEFAULT_CSV) -> None:
    if not csv_path.exists():
        print(f"[load_managers] no seed file at {csv_path}, nothing to do")
        return

    conn = get_connection()
    try:
        with conn.cursor() as cur, open(csv_path, newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            count = 0
            for row in reader:
                team_id = (row.get("team_id") or "").strip()
                manager_name = (row.get("manager_name") or "").strip()
                start_date = (row.get("start_date") or "").strip()
                end_date = (row.get("end_date") or "").strip() or None
                source = (row.get("source") or "").strip() or None
                if not team_id or not manager_name or not start_date:
                    continue

                cur.execute(
                    """
                    INSERT INTO dim_manager (name) VALUES (%s)
                    ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name
                    RETURNING manager_id
                    """,
                    (manager_name,),
                )
                manager_id = cur.fetchone()[0]

                cur.execute(
                    """
                    SELECT 1 FROM manager_tenure
                    WHERE team_id = %s AND manager_id = %s AND start_date = %s
                    """,
                    (team_id, manager_id, start_date),
                )
                if cur.fetchone():
                    continue

                cur.execute(
                    """
                    INSERT INTO manager_tenure (team_id, manager_id, start_date, end_date, source)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (team_id, manager_id, start_date, end_date, source),
                )
                count += 1
        conn.commit()
        print(f"[load_managers] loaded {count} new tenure rows from {csv_path.name}")
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", type=str, default=None)
    args = parser.parse_args()
    load(Path(args.csv) if args.csv else DEFAULT_CSV)
