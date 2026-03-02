"""
app.py — EIA Form 860m Renewable Capacity Dashboard

Stacked bar chart of renewable generation capacity additions (online + planned)
over a 5-year window (3 years back, 2 years forward), with filtering by
state, balancing authority, and technology set.
"""

from __future__ import annotations

import pandas as pd
import plotly.graph_objs as go
from dash import Dash, Input, Output, dcc, html

import data_loader
from data_loader import (
    RENEWABLE_TECHS,
    TODAY,
    WINDOW_END,
    WINDOW_START,
    _RAW_DF,
)

# ---------------------------------------------------------------------------
# Startup: build cached, window-filtered base dataset
# ---------------------------------------------------------------------------
_DF = _RAW_DF.copy()

# Ensure op_date is datetime for comparison
if not _DF.empty and "op_date" in _DF.columns:
    _DF["op_date"] = pd.to_datetime(_DF["op_date"])

# Apply date window
_WINDOW_DF = (
    _DF[
        (_DF["op_date"] >= pd.Timestamp(WINDOW_START))
        & (_DF["op_date"] <= pd.Timestamp(WINDOW_END))
    ].copy()
    if not _DF.empty
    else pd.DataFrame()
)

# Build dropdown option lists from the window-filtered data
def _sorted_options(series: pd.Series) -> list[dict]:
    values = sorted(series.dropna().astype(str).unique())
    return [{"label": v, "value": v} for v in values if v.strip()]


_STATE_OPTIONS = _sorted_options(_WINDOW_DF.get("State", pd.Series(dtype=str)))
_BA_OPTIONS = _sorted_options(
    _WINDOW_DF.get("Balancing Authority Code", pd.Series(dtype=str))
)

# ---------------------------------------------------------------------------
# App layout
# ---------------------------------------------------------------------------
app = Dash(__name__, title="EIA 860m Capacity Dashboard")

app.layout = html.Div(
    style={"fontFamily": "sans-serif", "maxWidth": "1400px", "margin": "0 auto", "padding": "16px"},
    children=[
        html.H2("EIA Form 860m — Renewable Capacity Additions", style={"marginBottom": "8px"}),
        html.P(
            f"Showing capacity additions from {WINDOW_START.strftime('%b %Y')} "
            f"to {WINDOW_END.strftime('%b %Y')}  |  "
            f"Source files: {len(data_loader.get_all_xlsx_paths())} Excel file(s) loaded",
            style={"color": "#666", "marginBottom": "16px"},
        ),

        # --- Filters row ---
        html.Div(
            style={"display": "flex", "gap": "16px", "flexWrap": "wrap", "marginBottom": "12px"},
            children=[
                html.Div(
                    style={"flex": "1", "minWidth": "200px"},
                    children=[
                        html.Label("State", style={"fontWeight": "bold"}),
                        dcc.Dropdown(
                            id="state-dropdown",
                            options=_STATE_OPTIONS,
                            multi=True,
                            placeholder="All States",
                            clearable=True,
                        ),
                    ],
                ),
                html.Div(
                    style={"flex": "1", "minWidth": "200px"},
                    children=[
                        html.Label("Balancing Authority", style={"fontWeight": "bold"}),
                        dcc.Dropdown(
                            id="ba-dropdown",
                            options=_BA_OPTIONS,
                            multi=True,
                            placeholder="All BAs",
                            clearable=True,
                        ),
                    ],
                ),
                html.Div(
                    style={"flex": "0 0 auto", "minWidth": "240px"},
                    children=[
                        html.Label("Technology filter", style={"fontWeight": "bold"}),
                        dcc.RadioItems(
                            id="tech-filter-radio",
                            options=[
                                {"label": "Renewables Only", "value": "renewables"},
                                {"label": "All Technologies", "value": "all"},
                            ],
                            value="renewables",
                            inline=True,
                            style={"marginTop": "6px"},
                            inputStyle={"marginRight": "4px"},
                            labelStyle={"marginRight": "16px"},
                        ),
                    ],
                ),
            ],
        ),

        # --- Chart ---
        dcc.Graph(id="capacity-chart", style={"height": "600px"}),

        # --- Summary ---
        html.Div(id="data-summary", style={"color": "#555", "marginTop": "8px"}),
    ],
)

# ---------------------------------------------------------------------------
# Callback
# ---------------------------------------------------------------------------
@app.callback(
    Output("capacity-chart", "figure"),
    Output("data-summary", "children"),
    Input("state-dropdown", "value"),
    Input("ba-dropdown", "value"),
    Input("tech-filter-radio", "value"),
)
def update_chart(
    selected_states: list[str] | None,
    selected_bas: list[str] | None,
    tech_filter: str,
) -> tuple[go.Figure, str]:

    if _WINDOW_DF.empty:
        fig = go.Figure()
        fig.update_layout(title="No data loaded — run fetcher.py to download files.")
        return fig, "No data available."

    df = _WINDOW_DF.copy()

    # -- State filter --
    if selected_states:
        df = df[df["State"].astype(str).isin(selected_states)]

    # -- BA filter --
    if selected_bas:
        df = df[df["Balancing Authority Code"].astype(str).isin(selected_bas)]

    # -- Technology filter --
    if tech_filter == "renewables":
        df = df[df["Technology_display"].isin(RENEWABLE_TECHS)]

    # -- Capacity column --
    cap_col = "Nameplate Capacity (MW)"
    if cap_col not in df.columns:
        # Try to find a capacity-like column
        candidates = [c for c in df.columns if "capacity" in c.lower() and "mw" in c.lower()]
        cap_col = candidates[0] if candidates else None

    if cap_col is None or df.empty:
        fig = go.Figure()
        fig.update_layout(title="No matching records for selected filters.")
        summary = "0 records — adjust filters."
        return fig, summary

    df[cap_col] = pd.to_numeric(df[cap_col], errors="coerce")
    df = df[df[cap_col].notna() & (df[cap_col] > 0)]

    # -- Group by month + technology --
    grouped = (
        df.groupby(["op_date", "Technology_display"])[cap_col]
        .sum()
        .reset_index()
    )
    grouped.rename(columns={cap_col: "MW"}, inplace=True)

    if grouped.empty:
        fig = go.Figure()
        fig.update_layout(title="No matching records for selected filters.")
        return fig, "0 records — adjust filters."

    # -- Technology ordering: largest total capacity at bottom --
    tech_totals = grouped.groupby("Technology_display")["MW"].sum().sort_values(ascending=False)
    tech_order = tech_totals.index.tolist()  # first = largest = bottom of stack

    # Pivot for easy trace building
    pivot = grouped.pivot_table(
        index="op_date", columns="Technology_display", values="MW", aggfunc="sum"
    ).fillna(0)
    pivot = pivot.reindex(columns=tech_order, fill_value=0)
    pivot = pivot.sort_index()

    # -- Build stacked bar traces --
    traces = []
    colors = _tech_colors(tech_order)
    for tech in tech_order:
        if tech not in pivot.columns:
            continue
        traces.append(
            go.Bar(
                x=pivot.index,
                y=pivot[tech],
                name=tech,
                marker_color=colors.get(tech),
            )
        )

    # -- Today vertical line annotation --
    today_ts = pd.Timestamp(TODAY)
    shapes = [
        dict(
            type="line",
            x0=today_ts,
            x1=today_ts,
            y0=0,
            y1=1,
            yref="paper",
            line=dict(color="#333", width=1.5, dash="dash"),
        )
    ]
    annotations = [
        dict(
            x=today_ts,
            y=1,
            yref="paper",
            text="Today",
            showarrow=False,
            xanchor="left",
            font=dict(size=11, color="#333"),
        )
    ]

    layout = go.Layout(
        barmode="stack",
        hovermode="x unified",
        legend=dict(orientation="v", x=1.01, y=1, xanchor="left"),
        xaxis=dict(
            title="Month",
            tickformat="%b %Y",
            tickangle=-45,
        ),
        yaxis=dict(title="Nameplate Capacity (MW)"),
        shapes=shapes,
        annotations=annotations,
        margin=dict(l=60, r=200, t=40, b=80),
        height=600,
    )

    fig = go.Figure(data=traces, layout=layout)

    # -- Summary text --
    total_mw = grouped["MW"].sum()
    record_count = len(df)
    tab_counts = df["_source_tab"].value_counts().to_dict() if "_source_tab" in df.columns else {}
    tab_str = ", ".join(f"{v} {k}" for k, v in tab_counts.items())
    summary = (
        f"{record_count:,} records ({tab_str})  |  "
        f"Total: {total_mw:,.0f} MW"
    )

    return fig, summary


def _tech_colors(techs: list[str]) -> dict[str, str]:
    """Assign consistent colors to technologies."""
    palette = {
        "Solar Photovoltaic": "#f4d03f",
        "Solar Thermal with Energy Storage": "#f39c12",
        "Solar Thermal without Energy Storage": "#e67e22",
        "Onshore Wind Turbine": "#27ae60",
        "Offshore Wind Turbine": "#1a7a44",
        "Conventional Hydroelectric": "#2980b9",
        "Hydroelectric Pumped Storage": "#1a5276",
        "Geothermal": "#e74c3c",
        "Batteries": "#8e44ad",
        "Biomass": "#795548",
        "Natural Gas Steam Turbine": "#95a5a6",
        "Natural Gas Fired Combined Cycle": "#7f8c8d",
        "Natural Gas Fired Combustion Turbine": "#636e72",
        "Nuclear": "#fd79a8",
        "Petroleum Liquids": "#2d3436",
        "Coal": "#212121",
    }
    # For any tech not in the palette, assign from a fallback sequence
    fallback = [
        "#00b894", "#00cec9", "#6c5ce7", "#fdcb6e", "#e17055",
        "#74b9ff", "#a29bfe", "#fd79a8", "#55efc4", "#ffeaa7",
    ]
    result = {}
    fi = 0
    for tech in techs:
        if tech in palette:
            result[tech] = palette[tech]
        else:
            result[tech] = fallback[fi % len(fallback)]
            fi += 1
    return result


if __name__ == "__main__":
    app.run(debug=True)
