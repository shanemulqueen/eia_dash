"""Compute generator-level capacity factors from EIA 860m + API generation data.

Run from the eia-capacity-dashboard directory:
    python capacity_factor.py

Reads:
  - data_loader._RAW_DF  (860m: Plant ID, Generator ID, Energy Source Code, etc.)
  - data/generation_raw.parquet  (EIA API generation)

Writes:
  - data/cf_lookup.parquet  (multi-level CF lookup table)
"""
from __future__ import annotations

import calendar
import os
from math import inf

import pandas as pd

from data_loader import _RAW_DF

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
AGE_LABELS = ["0-4yr", "5-14yr", "15+yr"]
MW_LABELS = ["0-20MW", "20-100MW", "100+MW"]

MIN_OBS_FOR_LEVEL = 10  # fall back to coarser level if n_obs < this

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
GEN_PATH = os.path.join(DATA_DIR, "generation_raw.parquet")
CF_PATH = os.path.join(DATA_DIR, "cf_lookup.parquet")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def days_in_month(dt: pd.Timestamp) -> int:
    return calendar.monthrange(dt.year, dt.month)[1]


def _weighted_avg_date(group: pd.DataFrame) -> pd.Timestamp:
    """Capacity-weighted average op_date as Timestamp."""
    cap = group["Nameplate Capacity (MW)"].fillna(0)
    total_cap = cap.sum()
    if total_cap == 0:
        return group["op_date"].min()
    epoch = pd.Timestamp("1970-01-01")
    op_s = (pd.to_datetime(group["op_date"]) - epoch).dt.total_seconds()
    weighted_s = (op_s * cap).sum() / total_cap
    return epoch + pd.Timedelta(seconds=weighted_s)


# ---------------------------------------------------------------------------
# Step A: prepare 860m plant+fuel aggregates
# ---------------------------------------------------------------------------
def prepare_860m(df_860: pd.DataFrame) -> pd.DataFrame:
    needed = {"Plant ID", "Energy Source Code", "Nameplate Capacity (MW)", "op_date",
              "Technology_display", "State"}
    missing = needed - set(df_860.columns)
    if missing:
        raise ValueError(f"Missing columns in 860m data: {missing}")

    df = df_860.copy()
    df["Plant ID"] = pd.to_numeric(df["Plant ID"], errors="coerce")
    df["Nameplate Capacity (MW)"] = pd.to_numeric(df["Nameplate Capacity (MW)"], errors="coerce")
    df = df.dropna(subset=["Plant ID", "Energy Source Code", "Nameplate Capacity (MW)", "op_date"])
    df = df[df["Nameplate Capacity (MW)"] > 0]

    # Aggregate to plant+fuel level
    agg_rows = []
    for (plant_id, esc), grp in df.groupby(["Plant ID", "Energy Source Code"]):
        total_mw = grp["Nameplate Capacity (MW)"].sum()
        avg_op_date = _weighted_avg_date(grp)
        technology = grp["Technology_display"].iloc[0]
        state = grp["State"].iloc[0]
        agg_rows.append({
            "Plant ID": plant_id,
            "Energy Source Code": esc,
            "total_mw": total_mw,
            "avg_op_date": avg_op_date,
            "technology": technology,
            "state": state,
        })

    return pd.DataFrame(agg_rows)


# ---------------------------------------------------------------------------
# Step B: load generation data
# ---------------------------------------------------------------------------
def load_generation() -> pd.DataFrame:
    gen = pd.read_parquet(GEN_PATH)
    gen["plant_id"] = pd.to_numeric(gen["plant_id"], errors="coerce")
    gen["generation_mwh"] = pd.to_numeric(gen["generation_mwh"], errors="coerce")
    gen["period"] = pd.to_datetime(gen["period"], format="%Y-%m")
    gen = gen.dropna(subset=["plant_id", "period", "generation_mwh"])
    return gen


# ---------------------------------------------------------------------------
# Steps C-E: merge, compute CF, bucket
# ---------------------------------------------------------------------------
def compute_cf(gen: pd.DataFrame, plant_fuel: pd.DataFrame) -> pd.DataFrame:
    gen = gen.drop(columns=["state"], errors="ignore")
    merged = gen.merge(
        plant_fuel,
        left_on=["plant_id", "fuel2002"],
        right_on=["Plant ID", "Energy Source Code"],
        how="inner",
    )

    merged["hours"] = merged["period"].apply(lambda d: days_in_month(d) * 24)
    merged["cf"] = merged["generation_mwh"] / (merged["total_mw"] * merged["hours"])
    merged["cf"] = merged["cf"].clip(0, 1.5)
    merged["month_of_year"] = merged["period"].dt.month

    merged["age_years"] = (merged["period"] - merged["avg_op_date"]).dt.days / 365.25
    merged["age_bucket"] = pd.cut(
        merged["age_years"],
        bins=[-inf, 4, 14, inf],
        labels=AGE_LABELS,
    )
    merged["mw_bucket"] = pd.cut(
        merged["total_mw"],
        bins=[0, 20, 100, inf],
        labels=MW_LABELS,
    )

    return merged


# ---------------------------------------------------------------------------
# Step F: aggregate lookup tables
# ---------------------------------------------------------------------------
def build_lookup_tables(merged: pd.DataFrame) -> pd.DataFrame:
    def agg(group_cols: list[str], level: str) -> pd.DataFrame:
        df = (
            merged.groupby(group_cols + ["month_of_year"])["cf"]
            .agg(mean_cf="mean", n_obs="count")
            .reset_index()
        )
        df["level"] = level
        return df

    cf_detailed = agg(["technology", "state", "age_bucket", "mw_bucket"], "detailed")
    cf_tech_state = agg(["technology", "state"], "tech_state")
    cf_tech = agg(["technology"], "tech")

    return pd.concat([cf_detailed, cf_tech_state, cf_tech], ignore_index=True)


# ---------------------------------------------------------------------------
# Public lookup function
# ---------------------------------------------------------------------------
def lookup_cf(
    technology: str,
    state: str,
    age_bucket: str,
    mw_bucket: str,
    month: int,
    cf_table: pd.DataFrame | None = None,
) -> float | None:
    """Look up mean CF, falling back from detailed → tech_state → tech."""
    if cf_table is None:
        cf_table = pd.read_parquet(CF_PATH)

    levels = [
        ("detailed", {"technology": technology, "state": state,
                      "age_bucket": age_bucket, "mw_bucket": mw_bucket,
                      "month_of_year": month}),
        ("tech_state", {"technology": technology, "state": state, "month_of_year": month}),
        ("tech", {"technology": technology, "month_of_year": month}),
    ]

    for level_name, filters in levels:
        subset = cf_table[cf_table["level"] == level_name].copy()
        for col, val in filters.items():
            if col in subset.columns:
                subset = subset[subset[col] == val]
        if not subset.empty and subset["n_obs"].iloc[0] >= MIN_OBS_FOR_LEVEL:
            return float(subset["mean_cf"].iloc[0])

    return None


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    print("[cf] Preparing 860m plant+fuel aggregates...")
    plant_fuel = prepare_860m(_RAW_DF)
    print(f"  {len(plant_fuel):,} plant+fuel combinations")

    print("[cf] Loading generation data...")
    gen = load_generation()
    print(f"  {len(gen):,} generation rows")

    print("[cf] Merging and computing capacity factors...")
    merged = compute_cf(gen, plant_fuel)
    print(f"  {len(merged):,} matched rows")

    print("[cf] Building lookup tables...")
    cf_all = build_lookup_tables(merged)
    cf_all.to_parquet(CF_PATH, index=False)
    print(f"  Saved {len(cf_all):,} lookup rows → {CF_PATH}")

    # Quick sanity check
    wind = cf_all[
        (cf_all["technology"] == "Onshore Wind Turbine") & (cf_all["level"] == "tech")
    ][["month_of_year", "mean_cf", "n_obs"]].sort_values("month_of_year")
    if not wind.empty:
        print("\n[cf] Onshore Wind national monthly CF:")
        print(wind.to_string(index=False))


if __name__ == "__main__":
    main()
