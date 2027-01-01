"""Postgres connection helper for the football data warehouse."""

import os
from pathlib import Path

import psycopg2
import psycopg2.extras

WAREHOUSE_DIR = Path(__file__).resolve().parent
ROOT_DIR = WAREHOUSE_DIR.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv(ROOT_DIR / ".env")

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://postgres:postgres@localhost:5432/football_warehouse",
)


def get_connection():
    return psycopg2.connect(DATABASE_URL)


def get_admin_connection():
    """Connect to the default 'postgres' maintenance DB (for CREATE DATABASE)."""
    import urllib.parse as up

    parsed = up.urlparse(DATABASE_URL)
    admin_url = up.urlunparse(parsed._replace(path="/postgres"))
    conn = psycopg2.connect(admin_url)
    conn.autocommit = True
    return conn


def ensure_database() -> None:
    import urllib.parse as up

    parsed = up.urlparse(DATABASE_URL)
    dbname = parsed.path.lstrip("/")
    conn = get_admin_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dbname,))
            if not cur.fetchone():
                cur.execute(f'CREATE DATABASE "{dbname}"')
    finally:
        conn.close()


def apply_schema() -> None:
    schema_sql = (WAREHOUSE_DIR / "schema.sql").read_text(encoding="utf-8")
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(schema_sql)
        conn.commit()
    finally:
        conn.close()


def dict_cursor(conn):
    return conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
