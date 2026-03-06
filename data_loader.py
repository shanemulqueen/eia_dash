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
DATA_DIR = os.path.join(os.path.dirname(__file__), "data")

# Columns we actually need — everything else is skipped at read time
_NEEDED_COLS = frozenset({
    "Plant ID",
    "Generator ID",
    "State",        # older files
    "Plant State",  # newer files (renamed to "State" after load)
    "Balancing Authority Code",
    "Technology",
    "Energy Source Code",
    "Nameplate Capacity (MW)",
    "Operating Month",
    "Operating Year",
    # Planned tab column name variants (renamed after load)
    "Planned Operation Month",
    "Planned Operation Year",
    "Planned Operating Month",
    "Planned Operating Year",
})

# Column renames applied after reading each tab
_COL_RENAME = {"Plant State": "State"}

_CACHE_PATH = os.path.join(DATA_DIR, "_cache.parquet")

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
    """Return sorted list of all 860m Excel file paths from ./data."""
    return sorted(glob.glob(os.path.join(DATA_DIR, "*generator*.xlsx")))


def _read_tab(path: str, sheet_name: str) -> pd.DataFrame | None:
    """Read a single tab, loading only needed columns.

    Uses a fast nrows=0 probe to detect the correct header row (older files
    use row 1; newer files that add a title row use row 2), then reads the
    full data with usecols to skip unused columns.
    """
    header_row = None
    for h in (1, 2):
        try:
            probe = pd.read_excel(path, sheet_name=sheet_name, header=h, nrows=2)
        except Exception:
            continue
        cols = [str(c).strip() for c in probe.columns]
        unnamed = sum(1 for c in cols if c.startswith("Unnamed:"))
        if unnamed < len(cols) / 2:
            header_row = h
            break

    if header_row is None:
        return None

    try:
        df = pd.read_excel(
            path,
            sheet_name=sheet_name,
            header=header_row,
            usecols=lambda c: str(c).strip() in _NEEDED_COLS,
        )
    except Exception:
        return None

    df.columns = [str(c).strip() for c in df.columns]
    df = df.rename(columns=_COL_RENAME)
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


def build_cumulative_matrix(
    df: pd.DataFrame,
    start_date: date,
    end_date: date,
) -> pd.DataFrame:
    """
    Build a cumulative installed capacity matrix.

    Index: monthly timestamps (freq='MS') from start_date to end_date.
    Columns: Technology_display values present in df.
    Values: cumulative sum of Nameplate Capacity (MW) where op_date <= month.

    Accumulation starts from the earliest op_date in df so pre-window
    capacity is correctly included.
    """
    cap_col = "Nameplate Capacity (MW)"
    months = pd.date_range(start=start_date, end=end_date, freq="MS")

    if df.empty or cap_col not in df.columns:
        return pd.DataFrame(index=months)

    df = df.copy()
    df[cap_col] = pd.to_numeric(df[cap_col], errors="coerce")
    df = df[df[cap_col].notna() & (df[cap_col] > 0)]

    if df.empty:
        return pd.DataFrame(index=months)

    # Monthly additions per (month, tech)
    monthly = (
        df.groupby(["op_date", "Technology_display"])[cap_col]
        .sum()
        .unstack(fill_value=0)
    )

    # Extend index from earliest data point through end_date to capture all history
    full_range = pd.date_range(
        start=monthly.index.min(),
        end=pd.Timestamp(end_date),
        freq="MS",
    )
    monthly = monthly.reindex(full_range, fill_value=0)

    # Cumulative installed capacity
    cumulative = monthly.cumsum()

    # Slice to requested display window
    return cumulative.loc[
        (cumulative.index >= pd.Timestamp(start_date))
        & (cumulative.index <= pd.Timestamp(end_date))
    ]


# ---------------------------------------------------------------------------
# Module-level cache — loaded once at import time
# ---------------------------------------------------------------------------
def _build_cache() -> pd.DataFrame:
    # Return parquet cache if it exists and is newer than all source files
    if os.path.exists(_CACHE_PATH):
        try:
            source_files = get_all_xlsx_paths()
            cache_mtime = os.path.getmtime(_CACHE_PATH)
            if source_files and all(os.path.getmtime(f) < cache_mtime for f in source_files):
                print("[data_loader] Loading from parquet cache...")
                return pd.read_parquet(_CACHE_PATH)
        except Exception:
            pass  # Fall through to rebuild

    try:
        raw = load_all_data()
        raw = build_op_date(raw)
        raw = normalize_technology(raw)
        try:
            save = raw.copy()
            cap_col = "Nameplate Capacity (MW)"
            if cap_col in save.columns:
                save[cap_col] = pd.to_numeric(save[cap_col], errors="coerce")
            save.to_parquet(_CACHE_PATH, index=False)
            print(f"[data_loader] Cache saved → {_CACHE_PATH}")
        except Exception as e:
            print(f"[data_loader] Warning: could not save cache: {e}")
        return raw
    except FileNotFoundError as exc:
        print(f"[data_loader] WARNING: {exc}")
        return pd.DataFrame()


_RAW_DF: pd.DataFrame = _build_cache()
