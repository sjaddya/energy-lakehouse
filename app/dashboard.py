"""The page that answers the question, reading Parquet and never Databricks.

Three charts, in the order the question is actually asked:

1. The answer, as four bars - average price in each quartile of wind+solar output.
2. Whether the answer is real - every hour plotted, so the reader can see the
   relationship rather than trust four averages that could hide anything.
3. Whether it is still true this week - the last seven days, price and output.

Charts 1 and 2 describe the same 2,114 hours as the headline figure above them,
because `export.py` filters once and everything here reads that one file. A page
whose chart and whose sentence describe different windows is a page that
contradicts itself without erroring.

On colour: the quartile bars use an ordinal blue ramp - hue carries renewable
output (the ordered variable), bar length carries price. Those are two different
measures, so the ramp is information rather than decoration. Every palette here
was run through the validator rather than chosen by eye; the orange trend line
sits below 3:1 against white, which is why it is directly labelled and why every
chart ships a table view underneath.

No dual-axis chart appears anywhere. Where two measures of different scale have
to be compared over time (chart 3), they are two stacked panels sharing one x
axis, which is the honest form: a second y scale invents whatever correlation
its alignment implies.
"""

from __future__ import annotations

from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "dashboard"

# ----------------------------------------------------------------- palette
# Validated with the data-viz validator, light surface #ffffff.
# Ordinal blue ramp (4 steps): all checks pass, light end 2.06:1 vs surface.
ORDINAL_BLUE = ["#84b9f3", "#519ced", "#2370cd", "#0f4a96"]
SERIES_BLUE = "#257de0"  # categorical slot 1
SERIES_ORANGE = "#f47230"  # categorical slot 2 - 2.88:1, carries a direct label
INK = "#191919"
INK_SECONDARY = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
SURFACE = "#ffffff"

STATUS = {"good": "#0aac23", "warning": "#fbb315", "critical": "#dc3c3d"}

FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'


@alt.theme.register("lakehouse", enable=True)
def chart_theme() -> dict:
    """Recessive chrome: hairline grid, no chart border, text in text inks.

    Registered through `alt.theme`, which replaced `alt.themes` in Altair 5.5.
    The old name still resolves in 6.x but warns, and a deprecation warning
    printed above a dashboard is its own small bug report.
    """
    return {
        "config": {
            "background": SURFACE,
            "font": FONT,
            "view": {"stroke": None},
            "axis": {
                "labelColor": INK_SECONDARY,
                "titleColor": INK_SECONDARY,
                "labelFontSize": 12,
                "titleFontSize": 12,
                "titleFontWeight": "normal",
                "gridColor": GRID,
                "gridWidth": 1,
                "domainColor": AXIS,
                "tickColor": AXIS,
                "labelFont": FONT,
                "titleFont": FONT,
            },
            "legend": {
                "labelColor": INK_SECONDARY,
                "titleColor": INK_SECONDARY,
                "labelFontSize": 12,
                "titleFontSize": 12,
                "labelFont": FONT,
                "titleFont": FONT,
                "symbolType": "square",
            },
        }
    }


# ------------------------------------------------------------------- data
BERLIN = "Europe/Berlin"

# Columns whose values are a Berlin wall-clock reading, not a UTC instant.
# `exported_from_load_at` is deliberately not in this list: that one really is an
# instant, stamped by the loader with datetime.now(UTC).
WALL_CLOCK_COLUMNS = ("hour_start_berlin", "newest_priced_hour", "newest_weather_hour")


def strip_false_utc(frame: pd.DataFrame) -> pd.DataFrame:
    """Drop the UTC tag Spark puts on columns that hold Berlin wall-clock times.

    The gold model converts to Europe/Berlin, so 23:00 in these columns means
    23:00 in Berlin. Databricks still hands the value back tagged with the
    session timezone, and Arrow faithfully carries that tag into the Parquet
    file - so the hour that `hour_of_day_berlin` calls 23 arrives labelled
    `2026-12-04 23:00:00+00:00`.

    Left alone the tag is not cosmetic. Vega parses the offset and renders in the
    *browser's* timezone, so a reader in Berlin sees every point shifted an hour
    and a tooltip headed "Hour (Berlin)" showing a time that is not Berlin. The
    freshness arithmetic drifts by the same hour. Dropping the tag keeps the
    clock reading, which is the part that was ever true.
    """
    out = frame.copy()
    for column in WALL_CLOCK_COLUMNS:
        if column in out.columns and getattr(out[column].dt, "tz", None) is not None:
            out[column] = out[column].dt.tz_localize(None)
    return out


def berlin_instant(value: object) -> pd.Timestamp:
    """Read a wall-clock value back as the real moment it names."""
    return pd.Timestamp(value).tz_localize(BERLIN)


@st.cache_data
def load(name: str) -> pd.DataFrame:
    path = DATA_DIR / f"{name}.parquet"
    if not path.exists():
        st.error(
            f"`{path.name}` is missing. Run `python scripts/export_dashboard_data.py` "
            "to produce it, or wait for the scheduled export."
        )
        st.stop()
    return strip_false_utc(pd.read_parquet(path))


def binned_median(hours: pd.DataFrame, bins: int = 14) -> pd.DataFrame:
    """Median price per band of wind+solar output.

    A median rather than a mean: the price distribution has a long upper tail
    (max 937 EUR/MWh against a median of 194), and a mean line would be dragged
    around by a handful of scarcity hours rather than describing the typical one.
    """
    banded = hours.assign(band=pd.cut(hours["wind_solar_mwh"], bins=bins))
    grouped = banded.groupby("band", observed=True).agg(
        wind_solar_mwh=("wind_solar_mwh", "median"),
        day_ahead_price_eur_mwh=("day_ahead_price_eur_mwh", "median"),
        hours=("day_ahead_price_eur_mwh", "size"),
    )
    # Bands holding almost nothing make the line lurch on 2 or 3 observations.
    return grouped[grouped["hours"] >= 10].reset_index(drop=True)


ICONS = {"good": "●", "warning": "▲", "critical": "■"}


def freshness_rows(meta: pd.Series) -> list[tuple[str, str, str, str]]:
    """(status, icon, label, detail) - icon and label always, never colour alone.

    The two sources are measured differently because they point in opposite
    directions in time, and treating them alike printed nonsense: the first
    render of this page said the electricity data was "-20 h old".

    A day-ahead price is published the afternoon BEFORE the hour it describes,
    so the newest priced hour is normally in the future and "age" is negative.
    What matters there is how far ahead the market is covered. Weather is an
    observation, so it can only ever be behind, and age is the right measure.

    Both hours are Berlin wall-clock readings (see `strip_false_utc`), so each is
    localised before it is subtracted from anything. Comparing a naive Berlin
    clock against a UTC `now` is an hour of silent error in winter and two in
    summer, in exactly the figure whose whole job is to be trusted.
    """
    now = pd.Timestamp.now(tz=BERLIN)

    priced = berlin_instant(meta["newest_priced_hour"])
    lead_h = (priced - now).total_seconds() / 3600
    if lead_h >= 0:
        price_row = ("good", "Day-ahead prices", f"published through {priced:%d.%m, %H:%M} Berlin")
    else:
        behind = -lead_h
        status = "warning" if behind < 24 else "critical"
        price_row = (status, "Day-ahead prices", f"newest hour {behind:.0f} h old")

    weather_age_h = (now - berlin_instant(meta["newest_weather_hour"])).total_seconds() / 3600
    weather_status = (
        "good" if weather_age_h < 48 else ("warning" if weather_age_h < 96 else "critical")
    )
    weather_row = (weather_status, "Weather observations", f"newest hour {weather_age_h:.0f} h old")

    rows = [price_row, weather_row]
    return [(status, ICONS[status], label, detail) for status, label, detail in rows]
    return rows


# ------------------------------------------------------------------- page
st.set_page_config(
    page_title="German power prices vs wind and solar",
    page_icon="chart_with_upwards_trend",
    layout="wide",
)

st.markdown(
    f"""<style>
    .stApp {{ background: {SURFACE}; }}
    .hero {{ font-size: 3.2rem; font-weight: 650; color: {INK};
             line-height: 1.05; letter-spacing: -0.02em; }}
    .hero-unit {{ font-size: 1.4rem; font-weight: 500; color: {INK_SECONDARY}; }}
    .caption {{ color: {INK_SECONDARY}; font-size: 0.9rem; }}
    </style>""",
    unsafe_allow_html=True,
)

hours = load("hours")
quartiles = load("quartiles")
meta = load("meta").iloc[0]

st.title("How much cheaper is German power in windy, sunny hours?")
st.markdown(
    f"<p class='caption'>Day-ahead wholesale price against wind and solar output, "
    f"hour by hour. {meta['window_start']:%d.%m.%Y} to {meta['window_end']:%d.%m.%Y} "
    f"&middot; {int(meta['charted_hours']):,} hours with a published price and a "
    f"complete generation mix, of {int(meta['window_hours']):,} in the window."
    f"</p>",
    unsafe_allow_html=True,
)

# ------------------------------------------------------------- hero figure
top = quartiles.loc[quartiles["quartile"] == 4].iloc[0]
bottom = quartiles.loc[quartiles["quartile"] == 1].iloc[0]
spread = top["day_ahead_price_eur_mwh_avg"] - bottom["day_ahead_price_eur_mwh_avg"]

left, right = st.columns([1, 2])
with left:
    st.markdown(
        f"<div class='hero'>&minus;&euro;{abs(spread):,.2f}"
        f"<span class='hero-unit'> /MWh</span></div>"
        f"<p class='caption'>The windiest, sunniest quarter of hours is this much "
        f"cheaper than the calmest, darkest quarter.</p>",
        unsafe_allow_html=True,
    )
with right:
    a, b, c = st.columns(3)
    a.metric("Calmest quarter", f"€{bottom['day_ahead_price_eur_mwh_avg']:,.0f}/MWh")
    b.metric("Windiest quarter", f"€{top['day_ahead_price_eur_mwh_avg']:,.0f}/MWh")
    c.metric("Hours at or below €0", f"{int(hours['is_cheap_or_negative_price'].sum()):,}")

# --------------------------------------------------------------- freshness
cols = st.columns(4)
for col, (status, icon, label, detail) in zip(cols, freshness_rows(meta), strict=False):
    col.markdown(
        f"<span style='color:{STATUS[status]};font-size:1.1rem'>{icon}</span> "
        f"<strong style='color:{INK}'>{label}</strong><br>"
        f"<span class='caption'>{detail}</span>",
        unsafe_allow_html=True,
    )
cols[2].markdown(
    f"<span style='color:{INK_SECONDARY};font-size:1.1rem'>●</span> "
    f"<strong style='color:{INK}'>Window anchor</strong><br>"
    f"<span class='caption'>{meta['anchor_day']:%d.%m.%Y}, newest complete day</span>",
    unsafe_allow_html=True,
)
cols[3].markdown(
    f"<span style='color:{INK_SECONDARY};font-size:1.1rem'>●</span> "
    f"<strong style='color:{INK}'>Exported</strong><br>"
    f"<span class='caption'>"
    f"{pd.Timestamp(meta['exported_from_load_at']).tz_convert(BERLIN):%d.%m.%Y %H:%M} Berlin"
    f"</span>",
    unsafe_allow_html=True,
)

st.divider()

# ------------------------------------------------- 1. the answer, as 4 bars
st.subheader("1. The answer")
st.markdown(
    "<p class='caption'>Every hour sorted by wind and solar output, cut into four "
    "equal groups. Darker bars are windier, sunnier hours.</p>",
    unsafe_allow_html=True,
)

labels = {1: "Q1 calmest", 2: "Q2", 3: "Q3", 4: "Q4 windiest"}
quartile_plot = quartiles.assign(
    label=quartiles["quartile"].map(labels),
    price=quartiles["day_ahead_price_eur_mwh_avg"].round(2),
    output=quartiles["wind_solar_mwh_avg"].round(0),
)
# The currency symbol is added here rather than in the chart's number format.
# Vega renders numbers with d3-format, whose grammar allows only `$` or `#` as
# the symbol slot - a euro sign makes the format string invalid, d3 throws while
# drawing, and Vega-Lite answers by rendering the axes and no marks at all. An
# empty grid with correct gridlines is a very convincing way to show nothing.
quartile_plot["price_label"] = quartile_plot["price"].map(lambda v: f"€{v:,.0f}")

bars = (
    alt.Chart(quartile_plot)
    .mark_bar(cornerRadiusEnd=4, size=52)
    .encode(
        x=alt.X("label:N", title=None, sort=list(labels.values()), axis=alt.Axis(labelAngle=0)),
        y=alt.Y("price:Q", title="Average price (€/MWh)", scale=alt.Scale(zero=True)),
        color=alt.Color(
            "label:N",
            scale=alt.Scale(domain=list(labels.values()), range=ORDINAL_BLUE),
            legend=None,
        ),
        tooltip=[
            alt.Tooltip("label:N", title="Quartile"),
            alt.Tooltip("price:Q", title="Average price (€/MWh)", format=",.2f"),
            alt.Tooltip("output:Q", title="Average wind+solar (MWh)", format=",.0f"),
            alt.Tooltip("hours:Q", title="Hours", format=","),
        ],
    )
)
# A fresh Chart rather than `bars.mark_text(...)`: deriving the label layer from
# the bar layer carries the bar's colour encoding into it, which then has to be
# overridden, and two colour definitions in one layered spec is a second way to
# get the same blank chart. Building it separately keeps the layers independent.
bar_labels = (
    alt.Chart(quartile_plot)
    .mark_text(dy=-10, fontSize=13, font=FONT, color=INK)
    .encode(
        x=alt.X("label:N", sort=list(labels.values())),
        y=alt.Y("price:Q"),
        text=alt.Text("price_label:N"),
    )
)
st.altair_chart((bars + bar_labels).properties(height=320), use_container_width=True)

with st.expander("Table view — the answer"):
    st.dataframe(
        quartile_plot[["label", "hours", "output", "price"]].rename(
            columns={
                "label": "Quartile",
                "hours": "Hours",
                "output": "Avg wind+solar (MWh)",
                "price": "Avg price (€/MWh)",
            }
        ),
        hide_index=True,
        use_container_width=True,
        # The table is the accessible route to the same numbers, so it formats
        # them the way the charts do - a bare 45457 beside an axis reading
        # 45,000 makes the reader convert before they can check one against
        # the other.
        column_config={
            "Hours": st.column_config.NumberColumn(format="%d"),
            "Avg wind+solar (MWh)": st.column_config.NumberColumn(format="localized"),
            "Avg price (€/MWh)": st.column_config.NumberColumn(format="%.2f"),
        },
    )

st.divider()

# ------------------------------------------- 2. every hour behind the answer
st.subheader("2. Every hour behind it")
st.markdown(
    "<p class='caption'>One dot per hour. Four averages can hide almost anything, "
    "so here is the whole distribution, with the median price per band of output "
    "drawn through it.</p>",
    unsafe_allow_html=True,
)

nearest = alt.selection_point(nearest=True, on="mouseover", fields=["wind_solar_mwh"], empty=False)
scatter_source = hours.assign(
    price=hours["day_ahead_price_eur_mwh"].round(2),
    output=hours["wind_solar_mwh"].round(0),
)
dots = (
    alt.Chart(scatter_source)
    .mark_circle(size=26, opacity=0.28, color=SERIES_BLUE)
    .encode(
        x=alt.X("output:Q", title="Wind and solar output (MWh in the hour)"),
        y=alt.Y("price:Q", title="Day-ahead price (€/MWh)"),
        tooltip=[
            alt.Tooltip("hour_start_berlin:T", title="Hour (Berlin)", format="%d.%m.%Y %H:%M"),
            alt.Tooltip("price:Q", title="Price (€/MWh)", format=",.2f"),
            alt.Tooltip("output:Q", title="Wind+solar (MWh)", format=",.0f"),
            alt.Tooltip("renewable_share:Q", title="Renewable share", format=".0%"),
        ],
    )
    .add_params(nearest)
)
median_source = binned_median(hours)
trend = (
    alt.Chart(median_source)
    # The overlay point does not inherit the line's colour - left unset it draws
    # in the default blue, which on a blue scatter reads as a second series
    # rather than as markers on this one.
    .mark_line(
        strokeWidth=2,
        color=SERIES_ORANGE,
        point=alt.OverlayMarkDef(size=44, filled=True, color=SERIES_ORANGE),
    )
    .encode(
        x=alt.X("wind_solar_mwh:Q"),
        y=alt.Y("day_ahead_price_eur_mwh:Q"),
        tooltip=[
            alt.Tooltip("wind_solar_mwh:Q", title="Wind+solar (MWh)", format=",.0f"),
            alt.Tooltip("day_ahead_price_eur_mwh:Q", title="Median price (€/MWh)", format=",.2f"),
            alt.Tooltip("hours:Q", title="Hours in band", format=","),
        ],
    )
)
# Anchored to the line's last point and lifted clear of it. The label is not
# decoration: orange measures 2.88:1 against white, below the 3:1 floor, and a
# visible name is the relief that makes the series identifiable without relying
# on the hue alone.
trend_label = (
    alt.Chart(median_source.tail(1))
    .mark_text(align="right", dx=-10, dy=-26, fontSize=13, font=FONT, color=SERIES_ORANGE)
    .encode(x="wind_solar_mwh:Q", y="day_ahead_price_eur_mwh:Q", text=alt.value("Median price"))
)
st.altair_chart((dots + trend + trend_label).properties(height=420), use_container_width=True)

with st.expander("Table view — median price per band of output"):
    st.dataframe(
        median_source.round(2).rename(
            columns={
                "wind_solar_mwh": "Wind+solar (MWh)",
                "day_ahead_price_eur_mwh": "Median price (€/MWh)",
                "hours": "Hours in band",
            }
        ),
        hide_index=True,
        use_container_width=True,
        column_config={
            "Wind+solar (MWh)": st.column_config.NumberColumn(format="localized"),
            "Median price (€/MWh)": st.column_config.NumberColumn(format="%.2f"),
            "Hours in band": st.column_config.NumberColumn(format="%d"),
        },
    )

st.divider()

# ------------------------------------------------------ 3. the last 7 days
st.subheader("3. The last seven days")
st.markdown(
    "<p class='caption'>Two panels, one shared time axis — deliberately not two "
    "y-scales on one plot, which would imply whatever correlation their alignment "
    "happened to produce.</p>",
    unsafe_allow_html=True,
)

recent = hours.loc[hours["in_recent_window"]].copy()
recent["price"] = recent["day_ahead_price_eur_mwh"].round(2)
recent["output"] = recent["wind_solar_mwh"].round(0)

if recent.empty:
    st.info("No hours in the recent window carry both a price and a complete mix yet.")
else:
    hover = alt.selection_point(
        nearest=True, on="mouseover", fields=["hour_start_berlin"], empty=False
    )
    # One tick a day. Left to itself the axis puts two ticks on each day and
    # formats both as "Sat 28.11", which reads as a duplicated label rather than
    # as midnight and midday.
    day_ticks = alt.Axis(format="%a %d.%m", tickCount={"interval": "day", "step": 1})
    base = alt.Chart(recent)
    price_panel = base.mark_line(strokeWidth=2, color=SERIES_BLUE).encode(
        # The top panel carries no x axis: the two panels share one time scale,
        # so drawing the dates twice states the same thing twice and costs the
        # space between the panels.
        x=alt.X("hour_start_berlin:T", title=None, axis=None),
        # Short, because a rotated axis title longer than its panel is tall gets
        # clipped by the panel edge - which is how this one first read "Price (€/".
        y=alt.Y("price:Q", title="€/MWh"),
        tooltip=[
            alt.Tooltip("hour_start_berlin:T", title="Hour (Berlin)", format="%d.%m.%Y %H:%M"),
            alt.Tooltip("price:Q", title="Price (€/MWh)", format=",.2f"),
        ],
    )
    output_panel = base.mark_area(
        line={"color": SERIES_ORANGE, "strokeWidth": 2}, color=SERIES_ORANGE, opacity=0.18
    ).encode(
        x=alt.X("hour_start_berlin:T", title=None, axis=day_ticks),
        y=alt.Y("output:Q", title="MWh"),
        tooltip=[
            alt.Tooltip("hour_start_berlin:T", title="Hour (Berlin)", format="%d.%m.%Y %H:%M"),
            alt.Tooltip("output:Q", title="Wind+solar (MWh)", format=",.0f"),
        ],
    )

    # The panel titles carry what the shortened axis titles no longer say.
    # `text` is required on TitleParams, so each one is built whole rather than
    # copied from a shared style object.
    def panel_title(text: str) -> alt.TitleParams:
        return alt.TitleParams(
            text=text,
            anchor="start",
            fontSize=13,
            fontWeight="normal",
            color=INK_SECONDARY,
            font=FONT,
        )

    st.altair_chart(
        alt.vconcat(
            price_panel.add_params(hover).properties(
                height=190, title=panel_title("Day-ahead price")
            ),
            output_panel.properties(height=190, title=panel_title("Wind and solar output")),
            spacing=22,
        ).resolve_scale(x="shared"),
        use_container_width=True,
    )

    with st.expander("Table view — the last seven days"):
        st.dataframe(
            recent[["hour_start_berlin", "price", "output", "renewable_share"]]
            .rename(
                columns={
                    "hour_start_berlin": "Hour (Berlin)",
                    "price": "Price (€/MWh)",
                    "output": "Wind+solar (MWh)",
                    "renewable_share": "Renewable share",
                }
            )
            .sort_values("Hour (Berlin)", ascending=False),
            hide_index=True,
            use_container_width=True,
            column_config={
                "Hour (Berlin)": st.column_config.DatetimeColumn(format="DD.MM.YYYY HH:mm"),
                "Price (€/MWh)": st.column_config.NumberColumn(format="%.2f"),
                "Wind+solar (MWh)": st.column_config.NumberColumn(format="localized"),
                "Renewable share": st.column_config.NumberColumn(format="percent"),
            },
        )

st.divider()
st.markdown(
    "<p class='caption'>Built from SMARD (Bundesnetzagentur) and DWD open data. "
    "This page reads Parquet files exported by the pipeline and never queries the "
    "warehouse — so it costs nothing to open, and it is exactly as current as the "
    "export timestamp above says it is. "
    "<a href='https://github.com/sjaddya/energy-lakehouse'>Source and method</a>.</p>",
    unsafe_allow_html=True,
)
