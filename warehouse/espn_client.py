"""Shared ESPN JSON fetch helper with retry/backoff, reused across warehouse ETL scripts."""

import json
import time
import urllib.error
import urllib.request

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def fetch_json(url: str, timeout: int = 15, retries: int = 3, backoff: float = 1.5) -> dict:
    last_exc = None
    for attempt in range(retries):
        req = urllib.request.Request(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise
            last_exc = exc
        except Exception as exc:  # noqa: BLE001 - we want to retry on any transient error
            last_exc = exc
        if attempt < retries - 1:
            time.sleep(backoff * (attempt + 1))
    raise last_exc
