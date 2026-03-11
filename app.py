"""
app.py — EIA Form 860m Renewable Capacity Dashboard

Stacked bar chart of cumulative installed renewable generation capacity
over a configurable date range, with filtering by state, balancing
authority, and technology set.
"""

from __future__ import annotations

import os
from datetime import date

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
    build_cumulative_matrix,
)
from capacity_factor import AGE_LABELS
from forecast import FORECAST_PATH

# ---------------------------------------------------------------------------
# Module-level forecast load
# ---------------------------------------------------------------------------
_FORECAST_DF: pd.DataFrame = (
    pd.read_parquet(FORECAST_PATH) if os.path.exists(FORECAST_PATH) else pd.DataFrame()
)

# ---------------------------------------------------------------------------
# Startup: build dropdown option lists from full raw dataset
# ---------------------------------------------------------------------------
def _sorted_options(series: pd.Series) -> list[dict]:
    values = sorted(series.dropna().astype(str).unique())
    return [{"label": v, "value": v} for v in values if v.strip()]


_STATE_OPTIONS = _sorted_options(_RAW_DF.get("State", pd.Series(dtype=str)))
_BA_OPTIONS = _sorted_options(
    _RAW_DF.get("Balancing Authority Code", pd.Series(dtype=str))
)

# ---------------------------------------------------------------------------
# App layout
# ---------------------------------------------------------------------------
app = Dash(__name__, title="EIA 860m Capacity Dashboard")

app.layout = html.Div(
    style={"fontFamily": "sans-serif", "maxWidth": "1400px", "margin": "0 auto", "padding": "16px"},
    children=[
        html.H2("EIA Form 860m — Cumulative Installed Renewable Capacity", style={"marginBottom": "8px"}),
        html.P(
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
                html.Div(
                    style={"flex": "0 0 auto"},
                    children=[
                        html.Label("Date range (capacity)", style={"fontWeight": "bold"}),
                        dcc.DatePickerRange(
                            id="capacity-date-range",
                            start_date=WINDOW_START,
                            end_date=WINDOW_END,
                            min_date_allowed=date(2020, 1, 1),
                            max_date_allowed=date(2035, 12, 31),
                            display_format="MMM YYYY",
                            style={"marginTop": "4px"},
                        ),
                    ],
                ),
            ],
        ),

        # --- Capacity chart ---
        dcc.Graph(id="capacity-chart", style={"height": "600px"}),

        # --- Summary ---
        html.Div(id="data-summary", style={"color": "#555", "marginTop": "8px"}),

        # --- Generation chart ---
        html.H3(
            "Estimated Monthly Generation (MWh)",
            style={"marginTop": "32px", "marginBottom": "4px"},
        ),
        html.Div(
            style={"display": "flex", "gap": "32px", "flexWrap": "wrap", "marginBottom": "8px"},
            children=[
                html.Div(children=[
                    html.Label("Facility Age", style={"fontWeight": "bold", "marginRight": "12px"}),
                    dcc.Checklist(
                        id="age-bucket-checklist",
                        options=[{"label": a, "value": a} for a in AGE_LABELS],
                        value=AGE_LABELS,
                        inline=True,
                        inputStyle={"marginRight": "4px"},
                        labelStyle={"marginRight": "16px"},
                    ),
                ]),
                html.Div(children=[
                    html.Label("Display", style={"fontWeight": "bold", "marginRight": "12px"}),
                    dcc.RadioItems(
                        id="gen-display-mode",
                        options=[
                            {"label": "Monthly", "value": "monthly"},
                            {"label": "Trailing 12-month sum", "value": "trailing12"},
                        ],
                        value="monthly",
                        inline=True,
                        inputStyle={"marginRight": "4px"},
                        labelStyle={"marginRight": "16px"},
                    ),
                ]),
                html.Div(children=[
                    html.Label("Date range (generation)", style={"fontWeight": "bold"}),
                    dcc.DatePickerRange(
                        id="gen-date-range",
                        start_date=WINDOW_START,
                        end_date=WINDOW_END,
                        min_date_allowed=date(2020, 1, 1),
                        max_date_allowed=date(2035, 12, 31),
                        display_format="MMM YYYY",
                        style={"marginTop": "4px"},
                    ),
                ]),
            ],
        ),
        dcc.Graph(id="generation-chart", style={"height": "600px"}),

    ],
)

# ---------------------------------------------------------------------------
# Callback
# ---------------------------------------------------------------------------
@app.callback(
    Output("capacity-chart", "figure"),
    Output("generation-chart", "figure"),
    Output("data-summary", "children"),
    Input("state-dropdown", "value"),
    Input("ba-dropdown", "value"),
    Input("tech-filter-radio", "value"),
    Input("capacity-date-range", "start_date"),
    Input("capacity-date-range", "end_date"),
    Input("age-bucket-checklist", "value"),
    Input("gen-display-mode", "value"),
    Input("gen-date-range", "start_date"),
    Input("gen-date-range", "end_date"),
)
def update_chart(
    selected_states: list[str] | None,
    selected_bas: list[str] | None,
    tech_filter: str,
    cap_start_str: str | None,
    cap_end_str: str | None,
    selected_ages: list[str] | None,
    gen_display_mode: str,
    gen_start_str: str | None,
    gen_end_str: str | None,
) -> tuple[go.Figure, go.Figure, str]:

    empty_gen_fig = go.Figure()
    empty_gen_fig.update_layout(title="No generation forecast available.")

    if _RAW_DF.empty:
        fig = go.Figure()
        fig.update_layout(title="No data loaded — run fetcher.py to download files.")
        return fig, empty_gen_fig, "No data available."

    # -- Parse capacity date range --
    # DatePickerRange returns YYYY-MM-DD strings
    def _parse_date(s: str | None, fallback: date) -> date:
        if not s:
            return fallback
        try:
            return date.fromisoformat(s[:10])
        except (ValueError, TypeError):
            return fallback

    start_date = _parse_date(cap_start_str, WINDOW_START)
    end_date = _parse_date(cap_end_str, WINDOW_END)
    gen_start_date = _parse_date(gen_start_str, WINDOW_START)
    gen_end_date = _parse_date(gen_end_str, WINDOW_END)

    # -- Apply state / BA / tech filters to full raw dataset --
    df = _RAW_DF.copy()

    if selected_states:
        df = df[df["State"].astype(str).isin(selected_states)]

    if selected_bas:
        df = df[df["Balancing Authority Code"].astype(str).isin(selected_bas)]

    if tech_filter == "renewables":
        df = df[df["Technology_display"].isin(RENEWABLE_TECHS)]

    # -- Build cumulative matrix --
    cumulative = build_cumulative_matrix(df, start_date, end_date)

    if cumulative.empty or cumulative.shape[1] == 0:
        fig = go.Figure()
        fig.update_layout(title="No matching records for selected filters.")
        return fig, empty_gen_fig, "0 records — adjust filters."

    # -- Technology ordering: largest total at bottom of stack --
    tech_totals = cumulative.sum().sort_values(ascending=False)
    tech_order = tech_totals.index.tolist()
    cumulative = cumulative.reindex(columns=tech_order, fill_value=0)

    # -- Build stacked bar traces --
    traces = []
    colors = _tech_colors(tech_order)
    for tech in tech_order:
        if tech not in cumulative.columns:
            continue
        traces.append(
            go.Bar(
                x=cumulative.index,
                y=cumulative[tech],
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
        yaxis=dict(title="Cumulative Installed Capacity (MW)"),
        shapes=shapes,
        annotations=annotations,
        margin=dict(l=60, r=200, t=40, b=80),
        height=600,
    )

    fig = go.Figure(data=traces, layout=layout)

    # -- Generation chart --
    gen_fig = _build_generation_figure(
        selected_states, selected_bas, tech_filter,
        gen_start_date, gen_end_date, tech_order, colors, selected_ages, gen_display_mode,
    )

    # -- Summary text --
    total_mw_at_end = cumulative.iloc[-1].sum() if not cumulative.empty else 0
    summary = (
        f"{start_date.strftime('%b %Y')} – {end_date.strftime('%b %Y')}  |  "
        f"Total installed at end of window: {total_mw_at_end:,.0f} MW"
    )

    return fig, gen_fig, summary


def _build_generation_figure(
    selected_states: list[str] | None,
    selected_bas: list[str] | None,
    tech_filter: str,
    start_date: date,
    end_date: date,
    tech_order: list[str],
    colors: dict[str, str],
    selected_ages: list[str] | None = None,
    display_mode: str = "monthly",
) -> go.Figure:
    """Build stacked bar figure for estimated monthly generation."""
    if _FORECAST_DF.empty:
        fig = go.Figure()
        fig.update_layout(title="Generation forecast not built — run forecast.py.")
        return fig

    fdf = _FORECAST_DF.copy()

    # Apply the same filters as capacity chart
    if selected_states:
        fdf = fdf[fdf["State"].astype(str).isin(selected_states)]
    if selected_bas:
        fdf = fdf[fdf["Balancing Authority Code"].astype(str).isin(selected_bas)]
    if tech_filter == "renewables":
        fdf = fdf[fdf["Technology_display"].isin(RENEWABLE_TECHS)]
    if selected_ages:
        fdf = fdf[fdf["age_bucket"].isin(selected_ages)]

    # Restrict to display date window
    fdf = fdf[
        (fdf["period"] >= pd.Timestamp(start_date))
        & (fdf["period"] <= pd.Timestamp(end_date))
    ]

    if fdf.empty:
        fig = go.Figure()
        fig.update_layout(title="No generation data for selected filters.")
        return fig

    # Aggregate to (period, Technology_display)
    gen_monthly = (
        fdf.groupby(["period", "Technology_display"])["estimated_gen_mwh"]
        .sum()
        .unstack(fill_value=0)
    )

    # Apply trailing 12-month rolling sum if requested
    if display_mode == "trailing12":
        gen_monthly = gen_monthly.rolling(12, min_periods=12).sum()

    # Use same tech ordering as capacity chart; keep only techs present here
    ordered = [t for t in tech_order if t in gen_monthly.columns]
    # Add any techs in gen not in capacity order
    extras = [t for t in gen_monthly.columns if t not in ordered]
    ordered = ordered + extras
    gen_monthly = gen_monthly.reindex(columns=ordered, fill_value=0)

    today_ts = pd.Timestamp(TODAY)
    shapes = [
        dict(
            type="line",
            x0=today_ts, x1=today_ts,
            y0=0, y1=1, yref="paper",
            line=dict(color="#333", width=1.5, dash="dash"),
        )
    ]
    annotations = [
        dict(
            x=today_ts, y=1, yref="paper",
            text="Today", showarrow=False,
            xanchor="left", font=dict(size=11, color="#333"),
        )
    ]

    gen_traces = []
    for tech in ordered:
        if tech not in gen_monthly.columns:
            continue
        gen_traces.append(
            go.Bar(
                x=gen_monthly.index,
                y=gen_monthly[tech],
                name=tech,
                marker_color=colors.get(tech),
                legendgroup=tech,
                showlegend=True,
            )
        )

    y_label = (
        "Trailing 12-month Generation (MWh)"
        if display_mode == "trailing12"
        else "Estimated Generation (MWh)"
    )
    gen_layout = go.Layout(
        barmode="stack",
        hovermode="x unified",
        legend=dict(orientation="v", x=1.01, y=1, xanchor="left"),
        xaxis=dict(
            title="Month",
            tickformat="%b %Y",
            tickangle=-45,
            type="date",
            rangeselector=dict(
                buttons=[
                    dict(count=1, label="1Y", step="year", stepmode="backward"),
                    dict(count=3, label="3Y", step="year", stepmode="backward"),
                    dict(count=5, label="5Y", step="year", stepmode="backward"),
                    dict(step="all", label="All"),
                ]
            ),
            rangeslider=dict(visible=True, thickness=0.06),
        ),
        yaxis=dict(title=y_label),
        shapes=shapes,
        annotations=annotations,
        margin=dict(l=60, r=200, t=40, b=80),
        height=600,
    )

    return go.Figure(data=gen_traces, layout=gen_layout)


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
