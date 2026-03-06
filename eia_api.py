"""EIA API v2 client with rate limiting."""
from __future__ import annotations

import time

import requests

BASE_URL = "https://api.eia.gov/v2/electricity/facility-fuel/data/"


def load_api_key(info_path: str = "info.txt") -> str:
    """Read eia_api key from info.txt (format: eia_api=<key>)."""
    with open(info_path) as f:
        for line in f:
            line = line.strip()
            if line.startswith("eia_api="):
                return line.split("=", 1)[1].strip()
    raise ValueError(f"eia_api key not found in {info_path}")


def fetch_page(
    api_key: str,
    fuel_codes: list[str],
    start: str,
    end: str,
    offset: int = 0,
    length: int = 5000,
) -> dict:
    """Single paginated request to facility-fuel endpoint."""
    params: dict = {
        "api_key": api_key,
        "frequency": "monthly",
        "data[0]": "generation",
        "start": start,
        "end": end,
        "length": length,
        "offset": offset,
    }
    for i, code in enumerate(fuel_codes):
        params[f"facets[fuel2002][{i}]"] = code

    resp = requests.get(BASE_URL, params=params, timeout=30)
    resp.raise_for_status()
    return resp.json()


def fetch_all(
    api_key: str,
    fuel_codes: list[str],
    start: str,
    end: str,
    requests_per_second: float = 2.0,
    max_retries: int = 5,
) -> list[dict]:
    """Fetch all pages for given fuel codes and date range."""
    rows: list[dict] = []
    offset = 0
    total = None

    while total is None or offset < total:
        for attempt in range(max_retries):
            try:
                data = fetch_page(api_key, fuel_codes, start, end, offset)
                break
            except Exception as exc:
                wait = 2 ** attempt
                print(f"  request error (attempt {attempt + 1}/{max_retries}): {exc} — retrying in {wait}s")
                time.sleep(wait)
        else:
            raise RuntimeError(f"Failed after {max_retries} attempts at offset {offset}")

        response = data["response"]
        total = int(response["total"])
        batch = response["data"]
        rows.extend(batch)
        offset += len(batch)
        print(f"  fetched {offset}/{total}")

        if offset < total:
            time.sleep(1 / requests_per_second)

    return rows


def test_connection(api_key: str) -> None:
    """Fetch 1 row and print result and total count."""
    data = fetch_page(api_key, fuel_codes=["SUN"], start="2024-01", end="2024-01", length=1)
    response = data["response"]
    print(f"Total rows available: {response['total']}")
    if response["data"]:
        print(f"Sample row: {response['data'][0]}")


if __name__ == "__main__":
    import os
    info_path = os.path.join(os.path.dirname(__file__), "info.txt")
    key = load_api_key(info_path)
    print("Testing EIA API connection...")
    test_connection(key)
