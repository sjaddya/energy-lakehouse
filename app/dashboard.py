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


def staleness_notice(meta: pd.Series) -> str:
    """A sentence, not a dot, when the export is old enough to mislead.

    A coloured dot in the freshness strip says something is off. It does not say
    what, or since when, and a reader who has never seen this page cannot tell a
    deliberate snapshot from a pipeline that died quietly - which are the same
    picture and very different facts. The second one costs trust the first does
    not, so past the threshold the page says it in words, with the date, before
    the first chart rather than after it.

    Two days is the threshold because the export runs hourly: by 48 h roughly 48
    consecutive runs have failed to leave a newer file behind, which is no longer
    explainable as one missed run. Returns "" when the export is current, so the
    caller can concatenate it unconditionally.
    """
    exported = pd.Timestamp(meta["exported_from_load_at"]).tz_convert(BERLIN)
    age_days = (pd.Timestamp.now(tz=BERLIN) - exported).total_seconds() / 86400
    if age_days < 2:
        return ""
    return (
        f"<p class='stale'><strong>This is a snapshot, not a live page.</strong> The "
        f"newest export is from {exported:%d.%m.%Y}, {age_days:.0f} days ago, so the "
        f"window below ends {meta['window_end']:%d.%m.%Y} rather than today. Every "
        f"figure here describes that window and is correct for it.</p>"
    )


# -------------------------------------------------------------- micro-charts
STRIP_LO, STRIP_HI = 0.0, 400.0  # shared price axis; 98% of charted hours fit


def quantile_strip(values: pd.Series, colour: str, width: int = 150) -> str:
    """A box-and-whisker shrunk to the size of a word, as inline SVG.

    An average is a claim with a shape behind it, and this page's own second
    chart exists because four averages can hide almost anything. Printing the
    shape beside the average costs one line of vertical space and stops the
    number reading as if every hour in that quartile cost the same.

    Both strips are drawn on ONE axis (STRIP_LO..STRIP_HI), which is the whole
    point: the quartile 4 box sits visibly left of the quartile 1 box and the
    reader sees the headline spread without reading a number. A per-strip axis
    would have scaled that difference away.

    98% of charted hours fall under 400 EUR/MWh, so the axis stops there and a
    whisker that runs past it gets a chevron instead of being silently cut. The
    alternative, an axis reaching the 937 EUR maximum, squashes both boxes into
    the left sixth of the strip and shows nothing.
    """
    height, pad = 26, 1
    span = STRIP_HI - STRIP_LO

    def x(value: float) -> float:
        clamped = min(max(value, STRIP_LO), STRIP_HI)
        return pad + (clamped - STRIP_LO) / span * (width - 2 * pad)

    lo, q1, med, q3, hi = (
        values.min(),
        values.quantile(0.25),
        values.median(),
        values.quantile(0.75),
        values.max(),
    )
    mid = height / 2
    overflow = (
        f"<path d='M{width - 7} {mid - 4} l5 4 l-5 4' fill='none' "
        f"stroke='{colour}' stroke-width='1.5'/>"
        if hi > STRIP_HI
        else ""
    )
    return (
        f"<svg viewBox='0 0 {width} {height}' width='100%' height='{height}' "
        f"role='img' aria-label='Price spread: lowest {lo:,.0f}, "
        f"quarter of hours below {q1:,.0f}, median {med:,.0f}, "
        f"three quarters below {q3:,.0f}, highest {hi:,.0f} euro per MWh.' "
        f"style='display:block;overflow:visible'>"
        f"<line x1='{pad}' y1='{mid}' x2='{width - pad}' y2='{mid}' "
        f"stroke='{GRID}' stroke-width='1'/>"
        f"<line x1='{x(lo):.1f}' y1='{mid}' x2='{x(hi):.1f}' y2='{mid}' "
        f"stroke='{colour}' stroke-width='1' opacity='0.55'/>"
        f"<rect x='{x(q1):.1f}' y='{mid - 5}' width='{max(x(q3) - x(q1), 2):.1f}' "
        f"height='10' rx='2' fill='{colour}' opacity='0.3'/>"
        f"<line x1='{x(med):.1f}' y1='{mid - 7}' x2='{x(med):.1f}' y2='{mid + 7}' "
        f"stroke='{colour}' stroke-width='2.5' stroke-linecap='round'/>"
        f"{overflow}</svg>"
    )


def proportion_strip(part: int, whole: int, colour: str, width: int = 150) -> str:
    """A filled track, deliberately a different mark from `quantile_strip`.

    This one encodes a share, not a distribution, so it must not read as the
    same kind of object sitting beside it. 44 of 2,114 draws as a sliver, which
    is the honest picture: those hours are rare, and a mark that made them look
    substantial would be the lie.
    """
    height, mid = 26, 13
    filled = max((part / whole) * width, 2.0) if whole else 0.0
    return (
        f"<svg viewBox='0 0 {width} {height}' width='100%' height='{height}' "
        f"role='img' aria-label='{part:,} of {whole:,} charted hours, "
        f"{part / whole * 100:.1f} per cent.' style='display:block'>"
        f"<rect x='0' y='{mid - 5}' width='{width}' height='10' rx='2' fill='{GRID}'/>"
        f"<rect x='0' y='{mid - 5}' width='{filled:.1f}' height='10' rx='2' "
        f"fill='{colour}'/></svg>"
    )


# ------------------------------------------------------------------- page
st.set_page_config(
    page_title="German power prices vs wind and solar",
    page_icon="chart_with_upwards_trend",
    layout="wide",
)

st.markdown(
    f"""<style>
    .stApp {{ background: {SURFACE}; }}

    /* Measure. layout="wide" caps nothing, so on a 1920px monitor the caption
       under the title set as a single ~1800px line - around 230 characters,
       roughly four times a readable measure. Streamlit has renamed this testid
       between versions, so the older name is listed alongside; requirements.txt
       pins 1.68.0, where stMainBlockContainer is the live one. If a future
       Streamlit renames it again the page loses its cap and nothing errors, so
       the paragraph rule below carries its own ch limit as a second line of
       defence. */
    div[data-testid="stMainBlockContainer"],
    div[data-testid="block-container"] {{ max-width: 1240px; }}
    .caption {{ color: {INK_SECONDARY}; font-size: 0.9rem; }}
    p.caption {{ max-width: 62ch; }}

    /* Masthead: provenance above the fold. It used to live in the footer, under
       three charts, where a reader deciding in ten seconds never reached it. */
    .masthead {{ display: flex; align-items: center; justify-content: space-between;
                 gap: 1rem; flex-wrap: wrap; padding-bottom: 0.85rem;
                 border-bottom: 1px solid {AXIS}; margin-bottom: 1.6rem; }}
    .masthead-mark {{ display: flex; align-items: center; gap: 0.55rem;
                      font-weight: 600; color: {INK}; font-size: 0.95rem; }}
    .masthead-dot {{ width: 13px; height: 13px; border-radius: 3px;
                     background: {ORDINAL_BLUE[3]}; }}
    .masthead-meta {{ color: {INK_SECONDARY}; font-size: 0.8rem; }}

    /* Hero. Was a fixed 3.2rem; clamp keeps it from overflowing its column at
       narrow widths and from shouting over the question at wide ones. It stays
       in text ink deliberately: the figure is the DIFFERENCE between quartile 1
       and quartile 4, so painting it any quartile's colour would say it belongs
       to that quartile. It belongs to neither. */
    .hero {{ font-size: clamp(2.6rem, 6.2vw, 4.4rem); font-weight: 600;
             color: {INK}; line-height: 0.98; letter-spacing: -0.03em;
             white-space: nowrap; font-variant-numeric: tabular-nums; }}
    .hero-unit {{ font-size: 0.26em; font-weight: 500; color: {INK_SECONDARY};
                  margin-left: 5px; letter-spacing: -0.01em; }}

    /* Stat strip. st.metric cannot do uppercase labels, tabular figures, or the
       phone layout below, so these are hand-built - which costs st.metric's
       built-in rendering and is why the markup is here rather than in a call. */
    /* Hero row. The hero figure is ~300px wide and the caption is capped at
       62ch, so stacking the stats underneath left most of a 1440px screen empty
       beside the hero. These sit side by side above 820px and stack below it,
       which is the one breakpoint this page has. */
    .herorow {{ display: flex; flex-wrap: wrap; gap: 3.4rem; align-items: flex-start;
                margin-top: 1.8rem; }}
    .heroblock {{ flex: 1 1 420px; min-width: 0; }}
    .statblock {{ flex: 1 1 440px; min-width: 0; }}

    /* Provenance. The question a reader cannot answer from charts alone is
       whether the author built the pipeline or found a spreadsheet and drew
       charts. Every figure in this strip is countable from the repository, which
       is why runtime and reliability are NOT here: those were measured against a
       pipeline that is currently stopped, and the notice above says so. */
    .prov {{ display: flex; flex-wrap: wrap; gap: 0.7rem 2.2rem; align-items: baseline;
             margin-top: 1.3rem; padding: 0.9rem 1.1rem; background: #fafafa;
             border: 1px solid {GRID}; border-radius: 6px; }}
    .prov-item {{ display: flex; align-items: baseline; gap: 0.4rem; }}
    .prov-n {{ font-weight: 600; color: {INK}; font-size: 0.95rem;
               font-variant-numeric: tabular-nums; }}
    .prov-l {{ color: {INK_SECONDARY}; font-size: 0.8rem; }}
    .prov-link {{ font-size: 0.8rem; }}

    .stats {{ display: flex; gap: 2.6rem; flex-wrap: wrap; }}
    .stat {{ min-width: 0; }}
    .stat-label {{ font-size: 0.75rem; font-weight: 500; letter-spacing: 0.04em;
                   text-transform: uppercase; color: {INK_SECONDARY};
                   margin-bottom: 0.3rem; }}
    .stat-value {{ font-size: 1.65rem; font-weight: 600; color: {INK};
                   line-height: 1; font-variant-numeric: tabular-nums; }}
    .stat-unit {{ font-size: 0.8rem; font-weight: 400; color: {INK_SECONDARY}; }}
    .stat-strip {{ margin-top: 0.55rem; }}
    .stat-note {{ font-size: 0.7rem; color: {INK_SECONDARY}; margin-top: 0.15rem; }}

    .freshness {{ display: flex; gap: 2rem; flex-wrap: wrap; margin-top: 1.5rem;
                  padding: 0.85rem 0; border-top: 1px solid {GRID};
                  border-bottom: 1px solid {GRID}; }}
    .fresh {{ display: flex; align-items: baseline; gap: 0.45rem; }}
    .fresh strong {{ color: {INK}; font-size: 0.85rem; font-weight: 500; }}

    .stale {{ margin: 1.3rem 0 0; padding: 0.85rem 1rem; background: #fffaf0;
              border-left: 3px solid {STATUS["warning"]}; border-radius: 0 6px 6px 0;
              font-size: 0.9rem; line-height: 1.55; color: {INK}; max-width: 70ch; }}

    .footer {{ padding-top: 1.3rem; border-top: 1px solid {AXIS}; }}
    .footer-name {{ font-size: 0.95rem; font-weight: 600; color: {INK}; }}

    /* The screen-reader half of "icon + label + colour, never colour alone".
       The icon is decorative to assistive tech, so without this a screen reader
       hears the label and the detail and never learns the status. */
    .sr-only {{ position: absolute; width: 1px; height: 1px; padding: 0;
                margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0);
                white-space: nowrap; border: 0; }}

    /* 820px, not 640px: the hero and a three-across stat row need about 916px
       between them, so the row wraps and strings break mid-value well before a
       phone breakpoint would catch it. */
    @media (max-width: 820px) {{
      .herorow, .stats, .freshness {{ display: block; }}
      .statblock {{ margin-top: 1.6rem; }}
      .prov {{ gap: 0.5rem 1.4rem; }}
      .stat {{ display: block; padding: 0.8rem 0; border-bottom: 1px solid {GRID}; }}
      .stat-head {{ display: flex; justify-content: space-between; align-items: baseline; }}
      .stat-label {{ margin-bottom: 0; text-transform: none; letter-spacing: 0;
                     font-size: 0.875rem; }}
      .stat-value {{ font-size: 1.35rem; }}
      .fresh {{ padding: 0.35rem 0; }}
      details > summary {{ min-height: 44px; display: flex; align-items: center; }}
    }}
    </style>""",
    unsafe_allow_html=True,
)

hours = load("hours")
quartiles = load("quartiles")
meta = load("meta").iloc[0]

st.markdown(
    f"<div class='masthead'>"
    f"<div class='masthead-mark'><span class='masthead-dot'></span>"
    f"Energy Lakehouse</div>"
    f"<div class='masthead-meta'>SMARD (Bundesnetzagentur) &middot; DWD "
    f"&middot; updated "
    f"{pd.Timestamp(meta['exported_from_load_at']).tz_convert(BERLIN):%d.%m.%Y}"
    f"</div></div>",
    unsafe_allow_html=True,
)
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

cheap_hours = int(hours["is_cheap_or_negative_price"].sum())

# Which quartile an hour belongs to is a decision the warehouse already made, so
# this does not re-derive the cut - it applies the boundaries the warehouse
# published in quartiles.parquet. The counts are then checked against that same
# file's `hours` column: if they ever disagree the strips are dropped rather than
# drawn, because a distribution that does not match the average printed above it
# is worse than no distribution at all.
bounds = quartiles.set_index("quartile")
in_quartile = {
    int(q): hours["day_ahead_price_eur_mwh"][
        hours["wind_solar_mwh"].between(row["wind_solar_mwh_min"], row["wind_solar_mwh_max"])
    ]
    for q, row in bounds.iterrows()
}
strips_agree = all(len(prices) == int(bounds.loc[q, "hours"]) for q, prices in in_quartile.items())

stats = [
    (
        "Calmest quarter",
        f"€{bottom['day_ahead_price_eur_mwh_avg']:,.0f}",
        "/MWh",
        quantile_strip(in_quartile[1], ORDINAL_BLUE[0]) if strips_agree else "",
        # Read from the same file the strip is drawn from, never typed in. A
        # literal here was correct for one export and wrong for the next: the
        # window rolls forward, the quartile sizes move, and a hardcoded count
        # becomes a caption that contradicts the picture beside it.
        f"spread of its {int(bounds.loc[1, 'hours']):,} hours, "
        f"€{STRIP_LO:,.0f}&ndash;{STRIP_HI:,.0f}",
    ),
    (
        "Windiest quarter",
        f"€{top['day_ahead_price_eur_mwh_avg']:,.0f}",
        "/MWh",
        quantile_strip(in_quartile[4], ORDINAL_BLUE[3]) if strips_agree else "",
        "same axis &mdash; the whole box sits lower",
    ),
    (
        "Hours at or below €0",
        f"{cheap_hours:,}",
        f"of {int(meta['charted_hours']):,}",
        proportion_strip(cheap_hours, int(meta["charted_hours"]), SERIES_ORANGE),
        f"{cheap_hours / int(meta['charted_hours']) * 100:.1f}% of charted hours",
    ),
]
stat_cells = "".join(
    f"<div class='stat'>"
    f"<div class='stat-head'><div class='stat-label'>{label}</div>"
    f"<div class='stat-value'>{value}"
    f"<span class='stat-unit'> {unit}</span></div></div>"
    f"<div class='stat-strip'>{strip}"
    f"<div class='stat-note'>{note}</div></div>"
    f"</div>"
    for label, value, unit, strip, note in stats
)
st.markdown(
    f"<div class='herorow'>"
    f"<div class='heroblock'>"
    f"<div class='hero'>&minus;&euro;{abs(spread):,.2f}"
    f"<span class='hero-unit'>/MWh</span></div>"
    f"<p class='caption'>The windiest, sunniest quarter of hours is this much "
    f"cheaper than the calmest, darkest quarter.</p>"
    f"</div>"
    f"<div class='statblock'><div class='stats'>{stat_cells}</div></div>"
    f"</div>",
    unsafe_allow_html=True,
)

# --------------------------------------------------------------- freshness
# Built as one list rather than zipped into four columns. The old version zipped
# two rows across four columns with strict=False and then overwrote cells 2 and 3
# by hand: correct only while freshness_rows returned exactly two rows, with
# nothing asserting it and no error if that ever changed.
STATUS_WORD = {"good": "", "warning": "Warning: ", "critical": "Critical: "}
fresh_items = [
    *freshness_rows(meta),
    (
        "neutral",
        "●",
        "Window anchor",
        f"{meta['anchor_day']:%d.%m.%Y}, newest complete day",
    ),
    (
        "neutral",
        "●",
        "Exported",
        f"{pd.Timestamp(meta['exported_from_load_at']).tz_convert(BERLIN):%d.%m.%Y %H:%M} Berlin",
    ),
]
st.markdown(
    "<div class='freshness'>"
    + "".join(
        f"<div class='fresh'>"
        f"<span style='color:{STATUS.get(status, INK_SECONDARY)}' aria-hidden='true'>"
        f"{icon}</span>"
        f"<div><strong><span class='sr-only'>{STATUS_WORD.get(status, '')}</span>"
        f"{label}</strong><br>"
        f"<span class='caption'>{detail}</span></div></div>"
        for status, icon, label, detail in fresh_items
    )
    + "</div>"
    + staleness_notice(meta),
    unsafe_allow_html=True,
)

# ------------------------------------------------------------- provenance
# Counted from the repository, not asserted from memory:
#   7 models      - dbt/models/{silver,gold,monitoring}/*.sql
#   51 dbt tests  - 15 singular in dbt/tests/*.sql + 36 declared in the schema ymls
#   147 unit tests- pytest, src/ at 99% line coverage
#   2,114 hours   - meta.charted_hours, the same filter the charts draw
# Runtime and scheduled reliability are deliberately absent. Both were measured
# against a pipeline that is currently stopped, so printing them beside a notice
# saying the page is a snapshot would be two claims contradicting each other on
# one screen - the precise failure this project keeps auditing itself for.
window_days = (meta["window_end"] - meta["window_start"]).days
provenance = [
    ("7", "dbt models, bronze to gold"),
    ("51", "dbt tests"),
    ("147", "Python unit tests"),
    (f"{int(meta['charted_hours']):,}", f"hours charted over {window_days} days"),
]
st.markdown(
    "<div class='prov'>"
    + "".join(
        f"<div class='prov-item'><span class='prov-n'>{figure}</span>"
        f"<span class='prov-l'>{label}</span></div>"
        for figure, label in provenance
    )
    + "<div class='prov-item prov-link'>"
    "<a href='https://github.com/sjaddya/energy-lakehouse'>Source and method</a>"
    "</div></div>",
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
st.altair_chart((bars + bar_labels).properties(height=320), width="stretch")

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
        width="stretch",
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
st.altair_chart((dots + trend + trend_label).properties(height=420), width="stretch")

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
        width="stretch",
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
        width="stretch",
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
            width="stretch",
            column_config={
                "Hour (Berlin)": st.column_config.DatetimeColumn(format="DD.MM.YYYY HH:mm"),
                "Price (€/MWh)": st.column_config.NumberColumn(format="%.2f"),
                "Wind+solar (MWh)": st.column_config.NumberColumn(format="localized"),
                "Renewable share": st.column_config.NumberColumn(format="percent"),
            },
        )

st.markdown(
    "<div class='footer'>"
    "<div class='footer-name'>Somyajeet Addya</div>"
    "<p class='caption'>Built from SMARD (Bundesnetzagentur) and DWD open data. "
    "This page reads Parquet files exported by the pipeline and never queries the "
    "warehouse &mdash; so it costs nothing to open, and it is exactly as current as "
    "the export timestamp above says it is. "
    "<a href='https://github.com/sjaddya/energy-lakehouse'>Source and method on "
    "GitHub</a>.</p></div>",
    unsafe_allow_html=True,
)
