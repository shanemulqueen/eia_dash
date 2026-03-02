"""
data_loader.py — EIA Form 860m data loading and transformation.

Reads Operating and Planned tabs from monthly generator Excel files,
normalizes column names, consolidates biomass technologies, and caches
the full dataset at module level for fast callback filtering.
"""

from __future__ import annotations

import glob
import os
from datetime import date
from dateutil.relativedelta import relativedelta

import pandas as pd

# ---------------------------------------------------------------------------
# Date window constants
# ---------------------------------------------------------------------------
TODAY = date.today()
WINDOW_START = TODAY - relativedelta(years=3)
WINDOW_END = TODAY + relativedelta(years=2)

# ---------------------------------------------------------------------------
# File discovery
# ---------------------------------------------------------------------------
LEGACY_DIRS = [
    os.path.expanduser("~/Github/2018"),
    os.path.expanduser("~/Github/2019"),
    os.path.expanduser("~/Github/2020"),
]
NEW_DATA_DIR = os.path.join(os.path.dirname(__file__), "data")

RENEWABLE_TECHS = {
    "Solar Photovoltaic",
    "Solar Thermal with Energy Storage",
    "Solar Thermal without Energy Storage",
    "Onshore Wind Turbine",
    "Offshore Wind Turbine",
    "Conventional Hydroelectric",
    "Hydroelectric Pumped Storage",
    "Geothermal",
    "Batteries",
    "Biomass",
}

BIOMASS_CODES = {
    "BLQ", "MSB", "MSN", "OBG", "OBL", "OBS", "SLW", "WDL", "WDS", "WWW"
}

# Planned tab → Operating tab column rename map (with fallback variants)
PLANNED_RENAME = {
    "Planned Operation Month": "Operating Month",
    "Planned Operation Year": "Operating Year",
    "Planned Operating Month": "Operating Month",
    "Planned Operating Year": "Operating Year",
}


def get_all_xlsx_paths() -> list[str]:
    """Return sorted list of all 860m Excel file paths from legacy dirs + ./data."""
    paths = []
    for d in LEGACY_DIRS:
        paths.extend(glob.glob(os.path.join(d, "*generator*.xlsx")))
    paths.extend(glob.glob(os.path.join(NEW_DATA_DIR, "*generator*.xlsx")))
    return sorted(set(paths))


def _read_tab(path: str, sheet_name: str) -> pd.DataFrame | None:
    """Read a single tab from an 860m Excel file, normalizing header names."""
    try:
        df = pd.read_excel(path, sheet_name=sheet_name, header=1)
    except Exception:
        return None

    # Normalize headers: strip whitespace and leading/trailing newlines (2018 files)
    df.columns = [str(c).strip() for c in df.columns]
    return df


def load_single_file(path: str) -> pd.DataFrame:
    """
    Read Operating and Planned tabs from one Excel file.
    Renames Planned date columns to match Operating schema.
    Adds _source_tab column ('Operating' or 'Planned').
    Returns concatenated DataFrame (may be empty if both tabs missing).
    """
    frames = []

    op = _read_tab(path, "Operating")
    if op is not None and not op.empty:
        op["_source_tab"] = "Operating"
        frames.append(op)

    pl = _read_tab(path, "Planned")
    if pl is not None and not pl.empty:
        pl = pl.rename(columns=PLANNED_RENAME)
        pl["_source_tab"] = "Planned"
        frames.append(pl)

    if not frames:
        return pd.DataFrame()

    return pd.concat(frames, ignore_index=True, sort=False)


def load_all_data() -> pd.DataFrame:
    """Load all 860m files and return raw concatenated DataFrame."""
    paths = get_all_xlsx_paths()
    if not paths:
        raise FileNotFoundError(
            "No generator Excel files found. Run fetcher.py to download data."
        )

    frames = []
    for path in paths:
        df = load_single_file(path)
        if not df.empty:
            frames.append(df)

    if not frames:
        return pd.DataFrame()

    return pd.concat(frames, ignore_index=True, sort=False)


def build_op_date(df: pd.DataFrame) -> pd.DataFrame:
    """
    Create 'op_date' datetime column from 'Operating Month' and 'Operating Year'.
    Rows with missing or invalid month/year are dropped.
    """
    df = df.copy()
    df["Operating Month"] = pd.to_numeric(df.get("Operating Month"), errors="coerce")
    df["Operating Year"] = pd.to_numeric(df.get("Operating Year"), errors="coerce")

    valid = df["Operating Month"].notna() & df["Operating Year"].notna()
    df = df[valid].copy()

    df["op_date"] = pd.to_datetime(
        {
            "year": df["Operating Year"].astype(int),
            "month": df["Operating Month"].astype(int),
            "day": 1,
        },
        errors="coerce",
    )

    df = df[df["op_date"].notna()].copy()
    return df


def normalize_technology(df: pd.DataFrame) -> pd.DataFrame:
    """
    Create 'Technology_display' column.
    Rows whose 'Energy Source Code' is in BIOMASS_CODES get 'Biomass'.
    All others copy from 'Technology'.
    """
    df = df.copy()

    energy_source = df.get("Energy Source Code", pd.Series(dtype=str))
    technology = df.get("Technology", pd.Series(dtype=str))

    is_biomass = energy_source.astype(str).str.strip().isin(BIOMASS_CODES)
    df["Technology_display"] = technology.astype(str).str.strip()
    df.loc[is_biomass, "Technology_display"] = "Biomass"

    return df


# ---------------------------------------------------------------------------
# Module-level cache — loaded once at import time
# ---------------------------------------------------------------------------
def _build_cache() -> pd.DataFrame:
    try:
        raw = load_all_data()
        raw = build_op_date(raw)
        raw = normalize_technology(raw)
        return raw
    except FileNotFoundError as exc:
        print(f"[data_loader] WARNING: {exc}")
        return pd.DataFrame()


_RAW_DF: pd.DataFrame = _build_cache()
