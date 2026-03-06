"""One-time crawl: fetch all renewable monthly generation from EIA API.

Run from the eia-capacity-dashboard directory:
    python crawl.py

Saves results to data/generation_raw.parquet.
Subsequent runs skip already-fetched (fuel_code, period) combinations.
"""
from __future__ import annotations

import os

import pandas as pd

from eia_api import fetch_all, load_api_key

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
RENEWABLE_FUEL_CODES = [
    "SUN", "WND", "WAT", "GEO",
    "OBG", "LFG", "WDS", "WAS", "AB", "BLQ",
    "MSB", "MSN", "OBL", "OBS", "SLW", "WDL", "WWW",
]

START = "2016-01"
END = "2025-12"
CHUNK_SIZE = 5          # fuel codes per request (avoids URL length limits)
REQUESTS_PER_SEC = 2.0

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
OUT_PATH = os.path.join(DATA_DIR, "generation_raw.parquet")


def _load_existing() -> pd.DataFrame | None:
    if os.path.exists(OUT_PATH):
        return pd.read_parquet(OUT_PATH)
    return None


def _already_fetched_keys(existing: pd.DataFrame) -> set[tuple[str, str]]:
    """Return set of (fuel2002, period) pairs already in the parquet."""
    if existing is None or existing.empty:
        return set()
    return set(zip(existing["fuel2002"], existing["period"]))


def _rows_to_df(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    if df.empty:
        return df

    rename = {
        "plantCode": "plant_id",
        "plantName": "plant_name",
        "primeMover": "prime_mover",
        "generation": "generation_mwh",
    }
    df = df.rename(columns={k: v for k, v in rename.items() if k in df.columns})

    # Keep only columns we care about
    keep = ["period", "plant_id", "plant_name", "fuel2002", "state", "prime_mover", "generation_mwh"]
    df = df[[c for c in keep if c in df.columns]]

    df["plant_id"] = pd.to_numeric(df["plant_id"], errors="coerce")
    df["generation_mwh"] = pd.to_numeric(df["generation_mwh"], errors="coerce")

    return df


def _drop_all_agg_rows(df: pd.DataFrame) -> pd.DataFrame:
    """Drop prime_mover == 'ALL' rows unless they are the only row for that plant+fuel+period."""
    if "prime_mover" not in df.columns:
        return df

    all_mask = df["prime_mover"] == "ALL"
    non_all = df[~all_mask]

    # For any plant+fuel+period that has non-ALL rows, drop the ALL row
    if non_all.empty:
        return df  # only ALL rows exist — keep them

    key_cols = ["period", "plant_id", "fuel2002"]
    non_all_keys = set(zip(non_all["period"], non_all["plant_id"], non_all["fuel2002"]))

    def keep_row(row: pd.Series) -> bool:
        if row["prime_mover"] != "ALL":
            return True
        # Keep ALL only if no non-ALL rows for same key
        return (row["period"], row["plant_id"], row["fuel2002"]) not in non_all_keys

    return df[df.apply(keep_row, axis=1)].copy()


def main() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    info_path = os.path.join(os.path.dirname(__file__), "info.txt")
    api_key = load_api_key(info_path)

    existing = _load_existing()
    fetched_keys = _already_fetched_keys(existing)

    if fetched_keys:
        print(f"[crawl] Existing data: {len(existing):,} rows, {len(fetched_keys):,} (fuel, period) combos already fetched.")
    else:
        print("[crawl] No existing data — full fetch.")

    combined = existing if (existing is not None and not existing.empty) else pd.DataFrame()

    # Chunk fuel codes to stay within URL length limits
    chunks = [
        RENEWABLE_FUEL_CODES[i:i + CHUNK_SIZE]
        for i in range(0, len(RENEWABLE_FUEL_CODES), CHUNK_SIZE)
    ]

    for chunk in chunks:
        fuel_label = ",".join(chunk)
        print(f"\n[crawl] Fetching fuels: {fuel_label}")
        rows = fetch_all(api_key, chunk, START, END, REQUESTS_PER_SEC)
        # Filter rows already in parquet
        new_rows = [
            r for r in rows
            if (r.get("fuel2002", ""), r.get("period", "")) not in fetched_keys
        ]
        print(f"  {len(new_rows)} new rows (of {len(rows)} fetched)")

        if new_rows:
            new_df = _rows_to_df(new_rows)
            new_df = _drop_all_agg_rows(new_df)
            combined = pd.concat([combined, new_df], ignore_index=True)
            combined.to_parquet(OUT_PATH, index=False)
            # Update fetched keys so subsequent chunks can skip correctly
            fetched_keys.update(zip(new_df["fuel2002"], new_df["period"].astype(str)))
            print(f"  Saved {len(combined):,} total rows → {OUT_PATH}")

    print(f"\n[crawl] Done. {len(combined):,} total rows in {OUT_PATH}")


if __name__ == "__main__":
    main()
