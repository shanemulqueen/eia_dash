"""
forecast.py — Build estimated monthly generation forecast (2021–2030).

Run once to create data/generation_forecast.parquet, which the Dash app
loads at startup to render the generation chart.

Usage:
    python forecast.py
"""
from __future__ import annotations

import calendar
import os
from math import inf

import numpy as np
import pandas as pd

from capacity_factor import AGE_LABELS, MW_LABELS
from data_loader import _RAW_DF

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
CF_PATH = os.path.join(DATA_DIR, "cf_lookup.parquet")
FORECAST_PATH = os.path.join(DATA_DIR, "generation_forecast.parquet")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
FORECAST_START = "2020-01"
FORECAST_END = "2032-12"
MIN_N_OBS = 10  # minimum observations to trust a CF level


# ---------------------------------------------------------------------------
# Core builder
# ---------------------------------------------------------------------------
def build_forecast(raw_df: pd.DataFrame | None = None) -> pd.DataFrame:
    """
    Cross-join generators × months, apply 3-level CF lookup, aggregate.

    Parameters
    ----------
    raw_df : DataFrame, optional
        Generator source (defaults to _RAW_DF from data_loader).

    Returns
    -------
    DataFrame with columns:
        period, Technology_display, State, Balancing Authority Code,
        age_bucket, mw_bucket, estimated_gen_mwh, nameplate_mw, n_generators
    """
    if raw_df is None:
        raw_df = _RAW_DF

    if raw_df.empty:
        print("[forecast] WARNING: _RAW_DF is empty — no forecast built.")
        return pd.DataFrame()

    # --- Step 1: select needed columns and drop incomplete rows ---
    needed = [
        "Plant ID", "Generator ID", "Technology_display", "State",
        "Balancing Authority Code", "Nameplate Capacity (MW)", "op_date",
    ]
    missing = [c for c in needed if c not in raw_df.columns]
    if missing:
        raise ValueError(f"Missing columns in source data: {missing}")

    gen_df = raw_df[needed].copy()
    gen_df["Nameplate Capacity (MW)"] = pd.to_numeric(
        gen_df["Nameplate Capacity (MW)"], errors="coerce"
    )
    gen_df = gen_df.dropna(subset=["op_date", "Nameplate Capacity (MW)"])
    gen_df = gen_df[gen_df["Nameplate Capacity (MW)"] > 0]
    print(f"[forecast] Generator rows: {len(gen_df):,}")

    # --- Step 2: cross-join with month range ---
    months = pd.date_range(FORECAST_START, FORECAST_END, freq="MS")  # 120 months
    print(f"[forecast] Months: {len(months)} ({months[0].date()} → {months[-1].date()})")

    gen_df["_k"] = 1
    months_df = pd.DataFrame({"period": months, "_k": 1})
    expanded = gen_df.merge(months_df, on="_k").drop(columns=["_k"])
    print(f"[forecast] Expanded rows: {len(expanded):,}")

    # --- Step 3: compute age buckets, MW buckets, hours per month ---
    expanded["op_date"] = pd.to_datetime(expanded["op_date"])
    expanded = expanded[expanded["period"] >= expanded["op_date"]]
    expanded["age_years"] = (
        (expanded["period"] - expanded["op_date"]).dt.days / 365.25
    )
    expanded["age_bucket"] = pd.cut(
        expanded["age_years"],
        bins=[-inf, 4, 14, inf],
        labels=AGE_LABELS,
    )
    expanded["mw_bucket"] = pd.cut(
        expanded["Nameplate Capacity (MW)"],
        bins=[0, 20, 100, inf],
        labels=MW_LABELS,
    )
    expanded["month_of_year"] = expanded["period"].dt.month
    expanded["hours"] = expanded["period"].apply(
        lambda d: calendar.monthrange(d.year, d.month)[1] * 24
    )

    # --- Step 4: vectorized 3-level CF lookup via merges ---
    cf_table = pd.read_parquet(CF_PATH)

    cf_d = (
        cf_table[cf_table["level"] == "detailed"]
        [["technology", "state", "age_bucket", "mw_bucket", "month_of_year", "mean_cf", "n_obs"]]
        .rename(columns={"mean_cf": "cf_d", "n_obs": "n_d"})
    )
    cf_ts = (
        cf_table[cf_table["level"] == "tech_state"]
        [["technology", "state", "month_of_year", "mean_cf", "n_obs"]]
        .rename(columns={"mean_cf": "cf_ts", "n_obs": "n_ts"})
    )
    cf_t = (
        cf_table[cf_table["level"] == "tech"]
        [["technology", "month_of_year", "mean_cf", "n_obs"]]
        .rename(columns={"mean_cf": "cf_t", "n_obs": "n_t"})
    )

    # Convert categoricals to str for merge compatibility
    expanded["age_bucket"] = expanded["age_bucket"].astype(str)
    expanded["mw_bucket"] = expanded["mw_bucket"].astype(str)
    cf_d["age_bucket"] = cf_d["age_bucket"].astype(str)
    cf_d["mw_bucket"] = cf_d["mw_bucket"].astype(str)

    expanded = expanded.merge(
        cf_d,
        left_on=["Technology_display", "State", "age_bucket", "mw_bucket", "month_of_year"],
        right_on=["technology", "state", "age_bucket", "mw_bucket", "month_of_year"],
        how="left",
    ).drop(columns=["technology", "state"], errors="ignore")

    expanded = expanded.merge(
        cf_ts,
        left_on=["Technology_display", "State", "month_of_year"],
        right_on=["technology", "state", "month_of_year"],
        how="left",
        suffixes=("", "_ts"),
    ).drop(columns=["technology", "state"], errors="ignore")

    expanded = expanded.merge(
        cf_t,
        left_on=["Technology_display", "month_of_year"],
        right_on=["technology", "month_of_year"],
        how="left",
        suffixes=("", "_t"),
    ).drop(columns=["technology"], errors="ignore")

    # --- Step 5: apply fallback hierarchy ---
    expanded["cf"] = np.where(
        expanded["n_d"].fillna(0) >= MIN_N_OBS, expanded["cf_d"],
        np.where(
            expanded["n_ts"].fillna(0) >= MIN_N_OBS, expanded["cf_ts"],
            expanded["cf_t"],
        ),
    )

    cf_coverage = expanded["cf"].notna().mean()
    print(f"[forecast] CF coverage: {cf_coverage:.1%}")

    # --- Step 6: estimate generation ---
    expanded["estimated_gen_mwh"] = (
        expanded["cf"].fillna(0)
        * expanded["Nameplate Capacity (MW)"]
        * expanded["hours"]
    )

    # --- Step 7: aggregate ---
    GROUP_COLS = [
        "period", "Technology_display", "State",
        "Balancing Authority Code", "age_bucket", "mw_bucket",
    ]
    forecast = (
        expanded.groupby(GROUP_COLS, observed=True)
        .agg(
            estimated_gen_mwh=("estimated_gen_mwh", "sum"),
            nameplate_mw=("Nameplate Capacity (MW)", "sum"),
            n_generators=("Plant ID", "count"),
        )
        .reset_index()
    )

    print(f"[forecast] Aggregated rows: {len(forecast):,}")
    return forecast


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    print("[forecast] Building generation forecast 2021–2030...")
    forecast = build_forecast()

    if forecast.empty:
        print("[forecast] Nothing to save.")
        return

    forecast.to_parquet(FORECAST_PATH, index=False)
    print(f"[forecast] Saved → {FORECAST_PATH}")

    # Sanity check: wind generation seasonal pattern
    wind = forecast[forecast["Technology_display"] == "Onshore Wind Turbine"]
    if not wind.empty:
        monthly = (
            wind.groupby("period")["estimated_gen_mwh"]
            .sum()
            .head(12)
            / 1e6  # TWh
        )
        print("\n[forecast] Onshore Wind — first 12 months (TWh):")
        for period, val in monthly.items():
            print(f"  {period.strftime('%Y-%m')}  {val:.2f} TWh")


if __name__ == "__main__":
    main()
