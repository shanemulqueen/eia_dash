"""
Tests for EIA 860m cumulative capacity calculations.

Run with: python -m pytest test_capacity.py -v
"""
import os
import pytest
import pandas as pd
from datetime import date

import data_loader

JAN_2026_PATH = os.path.join(os.path.dirname(__file__), "data", "january_generator2026.xlsx")
WIND_TECHS = {"Onshore Wind Turbine", "Offshore Wind Turbine"}
JAN_2026 = date(2026, 1, 1)


@pytest.fixture(scope="module")
def jan_2026_df():
    """Load and process the January 2026 EIA 860m file."""
    df = data_loader.load_single_file(JAN_2026_PATH)
    df = data_loader.build_op_date(df)
    df = data_loader.normalize_technology(df)
    return df


def test_jan_2026_file_exists():
    assert os.path.exists(JAN_2026_PATH), "January 2026 data file not found"


def test_wind_nameplate_capacity_jan_2026(jan_2026_df):
    """
    Cumulative wind nameplate capacity (Operating tab) as of January 2026.
    Loads only the January 2026 EIA file and sums MW for wind generators
    with op_date <= January 2026.
    """
    df = jan_2026_df[
        (jan_2026_df["_source_tab"] == "Operating")
        & (jan_2026_df["Technology_display"].isin(WIND_TECHS))
        & (jan_2026_df["op_date"] <= pd.Timestamp(JAN_2026))
    ].copy()

    cap_col = "Nameplate Capacity (MW)"
    df[cap_col] = pd.to_numeric(df[cap_col], errors="coerce")
    total_mw = df[cap_col].sum()

    print(f"\nWind capacity online as of Jan 2026: {total_mw:,.0f} MW")
    assert total_mw > 0, "Expected positive wind capacity"
    # Sanity check: US has ~150 GW+ of wind as of 2026
    assert total_mw > 100_000, f"Expected >100,000 MW of US wind, got {total_mw:,.0f} MW"


def test_wind_capacity_by_technology(jan_2026_df):
    """Break down wind capacity by onshore vs offshore."""
    df = jan_2026_df[
        (jan_2026_df["_source_tab"] == "Operating")
        & (jan_2026_df["Technology_display"].isin(WIND_TECHS))
        & (jan_2026_df["op_date"] <= pd.Timestamp(JAN_2026))
    ].copy()

    cap_col = "Nameplate Capacity (MW)"
    df[cap_col] = pd.to_numeric(df[cap_col], errors="coerce")
    by_tech = df.groupby("Technology_display")[cap_col].sum()

    print(f"\nWind by tech:\n{by_tech.to_string()}")
    for tech in WIND_TECHS:
        if tech in by_tech.index:
            assert by_tech[tech] > 0


@pytest.fixture(scope="module")
def operating_onshore_wind(jan_2026_df):
    """Operating onshore wind generators from the January 2026 file."""
    return jan_2026_df[
        (jan_2026_df["_source_tab"] == "Operating")
        & (jan_2026_df["Technology_display"] == "Onshore Wind Turbine")
    ]


def test_cumulative_onshore_wind_jan_2026(operating_onshore_wind):
    """
    Cumulative onshore wind capacity via build_cumulative_matrix as of Jan 2026.
    Expected: 160,083.8 MW ± 0.1%.
    """
    matrix = data_loader.build_cumulative_matrix(
        operating_onshore_wind, date(2026, 1, 1), date(2026, 1, 1)
    )
    total = matrix.loc[pd.Timestamp("2026-01-01"), "Onshore Wind Turbine"]
    expected = 160_083.8
    tolerance = 0.001
    print(f"\nCumulative onshore wind Jan 2026: {total:,.1f} MW (expected {expected:,.1f})")
    assert abs(total - expected) / expected <= tolerance, (
        f"Expected {expected:,.1f} MW ± {tolerance:.1%}, got {total:,.1f} MW"
    )


def test_cumulative_onshore_wind_dec_2025(operating_onshore_wind):
    """
    Cumulative onshore wind capacity via build_cumulative_matrix as of Dec 2025.
    Expected: 159,686.3 MW ± 0.1%.
    """
    matrix = data_loader.build_cumulative_matrix(
        operating_onshore_wind, date(2025, 12, 1), date(2025, 12, 1)
    )
    total = matrix.loc[pd.Timestamp("2025-12-01"), "Onshore Wind Turbine"]
    expected = 159_686.3
    tolerance = 0.001
    print(f"\nCumulative onshore wind Dec 2025: {total:,.1f} MW (expected {expected:,.1f})")
    assert abs(total - expected) / expected <= tolerance, (
        f"Expected {expected:,.1f} MW ± {tolerance:.1%}, got {total:,.1f} MW"
    )
