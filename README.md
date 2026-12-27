# Germany energy lakehouse

![CI](https://github.com/sjaddya/energy-lakehouse/actions/workflows/ci.yml/badge.svg?branch=main)

> How much cheaper is Germany's wholesale electricity in windy, sunny hours — and which
> weather produced them? An hourly pipeline over Bundesnetzagentur (SMARD) market data and
> Deutscher Wetterdienst (DWD) weather observations.

**Status:** running. Ingestion, silver and gold are built on Databricks over an `energy`
catalog — see [`docs/data-dictionary.md`](docs/data-dictionary.md) for every table and
column. Two Lakeflow jobs load and rebuild it on a schedule, a run log records what each run
brought in, and CI checks the Python and the dbt project on every push. Data quality is
tested in dbt: 51 data tests plus 6 unit tests on the formulas. The dashboard is built,
rendered and checked against real exported Parquet; publishing it is the next step.

---

## The problem

A household on a dynamic electricity tariff pays the hourly wholesale price, and has to
decide when to charge the car or run the heat pump. An energy analyst has to tell whether
an unusual price was explained by the weather or by something else.

SMARD publishes the price, the generation mix and the load; DWD publishes the weather. Each
series is charted on its own, and nothing quantifies the relationship between them. Today
someone has to join the three by eye.

**The question this answers:** over the last 90 days, how much cheaper was the day-ahead
price in hours in the top quartile of wind and solar output than in the bottom quartile,
and which weather conditions produced those hours?

## Architecture

![Architecture](docs/diagrams/architecture.png)

| Layer | What happens | Tools |
|---|---|---|
| Ingestion | SMARD: hourly JSON in weekly chunks, re-fetching the last 48 h because values are revised. DWD: one ZIP per station, downloaded whole and merged | Python, httpx, retries with backoff |
| Bronze | Raw payloads exactly as published, plus `load_id`, `fetched_at` and the source watermark | Delta tables, Databricks Free Edition |
| Silver | UTC, typed, deduplicated; `-999` and `null` become null; every DWD timestamp shifted back one hour | Delta, dbt |
| Gold | Hourly fact joining price, generation mix, renewable share and weather; the quartile comparison that answers the question; one view that resolves the dashboard's date windows | dbt |
| Serving | Parquet export to a dashboard with the headline number, the quartile chart and three freshness indicators | Streamlit |
| Orchestration & CI/CD | Hourly job with retries and failure alerts; data tests that fail the run; a monitoring table of rows, duration and failures | Lakeflow / GitHub Actions |

## Data sources

| Source | Series | Licence |
|---|---|---|
| SMARD (Bundesnetzagentur) | day-ahead price DE/LU, realised generation by fuel, grid load — hourly | CC BY 4.0 — *Data: Bundesnetzagentur \| SMARD.de* |
| DWD Open Data | hourly mean wind speed and sunshine duration at 8 stations | CC BY 4.0 — *Datenbasis: Deutscher Wetterdienst, Einzelwerte gemittelt* |

Source research, every filter ID proved against the published CSVs, and every trap found:
[`docs/smard-notes.md`](docs/smard-notes.md) and [`docs/dwd-notes.md`](docs/dwd-notes.md).

## Results

Measured, not estimated, and read off the scheduled pipeline as it runs. The headline moves
every day, because the window is the 90 days ending on the newest complete one — the figures
here are the ones the dashboard exported on 04.12.2026, and the dashboard always states its
own anchor day rather than trusting this table to stay current.

| Measure | Value |
|---|---|
| Headline: price difference, top vs bottom quartile | **−€164.85/MWh** (€100.14 vs €264.99), 90 days to 04.12.2026 |
| Hours behind that number | 2,114 of the 2,161 in the window, both published as columns |
| Known upstream gap | SMARD publishes no day-ahead price for 21.11.2026 — 24 rows, 24 nulls, in the live API |
| Data freshness (source → gold) | SMARD under 1 h 25 min; DWD 18 h measured against a 48 h threshold |
| Rows per run / total rows | 8,736 per weekly SMARD chunk; 181,285 power + 306,230 weather |
| Pipeline runtime | 273 s hourly, measured over the 7 days to 08.12.2026: `bronze_smard` 150 s avg (124-188 s, n=143), `dbt_build` 123 s avg (77-195 s, n=128) |
| Tests (unit / integration / data) | 138 / 1 / 46 |
| Scheduled reliability | 15 of 168 hourly runs failed in the 7 days to 08.12.2026 — two upstream data incidents, no code defect |
| Monthly cost | €0 on Databricks Free Edition — 56-62 DBU/day measured in `system.billing.usage`, against an allowance Databricks publishes nowhere |

## Key decisions

Written up in [`docs/decisions/`](docs/decisions/).

- **Sunshine duration instead of solar radiation.** DWD radiation ends five weeks in the
  past and covers 41 stations; sunshine duration is current and covers 203. Measuring how
  *long* the sun shone rather than how *strongly* is the cost. Radiation moves to v2.
- **Every DWD timestamp is shifted back one hour.** The documentation does not state
  whether a timestamp labels the start or the end of its hour, so it was measured:
  correlating sunshine against solar generation peaked at a one-hour shift (0.846, against
  0.803 at zero and 0.706 the other way). DWD stamps the hour's end; SMARD stamps its start.
- **The gold join to weather is left, not inner, and the hours it keeps are flagged.** The
  three sources arrive at different times: the day-ahead price about 33 hours ahead of real
  time, generation 1.5 hours behind, weather about 1.5 days behind. An inner join across all
  three would have been the safe default when power covered fewer hours than weather. It no
  longer does — power covers 13,441 hours and weather 13,200 of them — so an inner join would
  discard 241 hours of price and generation to avoid a null wind speed the headline number
  never reads. Instead every row carries `has_price`, `has_weather` and `mix_is_complete`, and
  each model drops only what its own claim cannot be made without.
- **Sample data is not committed.** It is public, versioned at source, and large. The
  station IDs, URL patterns and row counts in `docs/` are enough to reproduce it.

## How to run it

Requirements: Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/sjaddya/energy-lakehouse.git
cd energy-lakehouse
cp .env.example .env        # then fill in real values
uv sync
uv run python -m pytest
```

The commands are written as `uv run python -m <tool>` rather than `uv run <tool>`: on
Windows with Smart App Control enabled, the generated `.exe` launchers inside a virtual
environment are blocked, while running the module is not.

### Building the tables

Ingestion runs as Databricks notebooks. Everything downstream of bronze is dbt, against a
Databricks SQL warehouse. With `DATABRICKS_HOST`, `DATABRICKS_HTTP_PATH` and
`DATABRICKS_TOKEN` set in the environment:

```bash
uv run python -m dbt.cli.main debug --project-dir dbt --profiles-dir dbt   # check the connection
uv run python -m dbt.cli.main seed  --project-dir dbt --profiles-dir dbt   # load the lookups
uv run python -m dbt.cli.main run   --project-dir dbt --profiles-dir dbt   # build silver + gold
```

Models are materialised as tables and rebuilt in full, because each layer is a deterministic
function of the one below it. The exception is `gold.dashboard_hours`, a view: it adds no facts
to `gold.hourly_market`, only which date window each hour falls in, and materialising a filter
buys no speed while introducing something that can go stale.

Rebuilding a table drops its Unity Catalog comments, so `persist_docs` reapplies the
descriptions in `dbt/models/silver/schema.yml` and `dbt/models/gold/schema.yml` after each run;
those descriptions are what `docs/data-dictionary.md` is generated from.

Two date windows are declared once, as dbt variables in `dbt_project.yml`: `headline_days`
(90) and `recent_days` (7). Both are measured back from the newest Berlin date in the data
rather than from today, so that a pipeline which stopped loading cannot silently shrink the
period a published number describes. `gold.dashboard_hours` resolves them and publishes the
anchor it used.

On Windows, run dbt from PowerShell rather than Git Bash: Git Bash rewrites environment
variables whose value starts with `/`, which turns `DATABRICKS_HTTP_PATH` into a local path.

## Testing

- `uv run python -m pytest` — Python unit tests, no network; external APIs are mocked with respx
- `uv run python -m pytest --run-integration` — also runs tests against the live APIs
- `dbt test` — 45 tests against the warehouse, in three kinds:
  - **40 data tests** on the real tables: grain and uniqueness, not-nulls, value ranges, and
    fourteen assertions written as SQL in `dbt/tests/` for the rules a range cannot express — that
    every series named in the seed has realised data, that silver keeps the newest bronze hour,
    that a Berlin day holds 23, 24 or 25 hours, that no MWh series is negative, that each day
    holds exactly one row per series per hour up to today, that every DWD row lands in silver
    exactly one hour earlier carrying the same value, that no weather station has gone quiet,
    and that the headline window ends on a day the headline can actually describe.
  - **3 freshness tests**, one per source, shaped differently because the sources are: gold at
    most 2 h behind the newest hour bronze holds, tomorrow's prices present after 14:00 Berlin,
    the newest weather observation under 48 h old. All three fail the run. The two that compare
    against the wall clock warned rather than failed until the loads were scheduled, and the one
    word that changed it is `clock_freshness_severity` in `dbt_project.yml`.
  - **6 unit tests** on fixed input rows, in `dbt/models/*/unit_tests.yml`. These are the only
    tests that can judge a formula, because they choose the inputs. The wind direction mean of
    350° and 10° must be 0° and not the arithmetic 180°; missing sunshine must be a known
    zero at night and stay a gap by day; an hour missing one generation series must be flagged
    incomplete rather than reporting a confident, too-low total.

## Orchestration

Two Lakeflow jobs, both serverless, both reading this repository through a Databricks Git
folder. Separate jobs rather than one, because the two sources publish on different clocks and
a weather download has no business holding up a price load.

| Job | Schedule (Europe/Berlin) | Tasks | Why that cadence |
|---|---|---|---|
| `energy-lakehouse hourly` | `0 20 * * * ?` — every hour at :20 | `bronze_smard` → `dbt_build` | SMARD publishes realised generation about an hour late, so :20 clears the delay with margin |
| `energy-lakehouse weather` | `0 40 8,20 * * ?` — twice a day at :40 | `bronze_dwd` | DWD publishes about once a day, so six-hourly spent three runs in four writing nothing — see below |

Five choices worth naming:

- **The weather cadence was set by guesswork and corrected by measurement.** Six-hourly was
  reasoned from a freshness threshold: DWD's newest observation is 18 h old, 18 + 6 = 24 h,
  comfortably inside 48 h. The run log then showed what that reasoning had missed. Across a
  full day, two of three weather runs inserted nothing at all — each read 294,160 rows and
  wrote zero — because DWD publishes about once a day, not four times. The threshold was
  never the binding constraint; the publication clock was. Twice daily halves the read and
  still leaves room: 18 h of observation age plus a 12 h worst-case wait is 30 h against the
  48 h threshold. Once daily would have cut the read further and left 42 h — six hours of
  margin, close enough that one late DWD publication fails the build. The measurement said
  "run less often"; the threshold said how much less. This is the first cadence in the
  project chosen from measured behaviour rather than from a documented limit, and
  `energy.monitoring.pipeline_runs` is the only reason the difference was visible.
- **The load and the dbt build are tasks in one job, not two jobs.** `max_power_lag_hours: 2`
  measures gold against bronze, so it constrains job *composition* rather than cadence: split
  them and the test fails whenever the two drift apart. The clock-based weather test is the
  mirror image — it constrains cadence and says nothing about composition.
- **Retries are per-task and asymmetric**: twice with a five-minute gap for the notebooks,
  because an HTTP fetch fails transiently, and once for dbt, because a failing test is a
  verdict rather than a flake and retrying it only delays the alert.
- **The schedules do not overlap.** The weather job starts at :40 and finishes in ~145 s, well
  clear of the hourly load at :20. Delta would give consistent reads either way, but a dbt run
  that began mid-load would measure freshness against the pre-load snapshot and report an age
  that was true a minute ago.
- **A late run is skipped, not stacked.** `max_concurrent_runs: 1` with the queue disabled, so
  an hour that overruns is simply missed; the next hour re-fetches it, because `DAYS_BACK`
  only bounds a first empty load and later runs follow the high-water mark.

No token is involved in a scheduled run. The dbt task names a warehouse and lets Databricks
generate the profile, so the three environment variables in `profiles.yml` — which exist for
local runs — are never read in the job.

The one operational trap: a Git-folder job runs the **last-pulled** state of the folder, not
the branch head. Pushing to `main` changes nothing in Databricks until the folder is pulled.

## The dashboard

[`app/dashboard.py`](app/dashboard.py) — three charts, in the order the question is actually
asked: the answer as four bars, every hour behind it, and whether it still holds this week.

**It reads Parquet files and never queries Databricks.** That is the whole design, and each
reason on its own would be enough:

- a public page that queries the warehouse needs a token wherever it is hosted, and the one
  rule this project has never bent is that the token lives outside the repository;
- Free Edition serverless has a daily allowance, so a page anyone can open is an allowance
  anyone can spend — and running out is the one failure nothing here can see;
- a sleeping warehouse takes tens of seconds to wake. A file does not sleep.

The cost is that the page is exactly as old as the last export, which is why `meta.parquet`
carries the window bounds and both freshness timestamps: the page states its own age in
words instead of implying it is live.

[`src/energy_lakehouse/export.py`](src/energy_lakehouse/export.py) defines what is exported
and is unit-tested without a warehouse. The filter is the part worth naming:

```sql
WHERE in_headline_window AND has_price AND mix_is_complete
```

`in_headline_window` alone is not "the data behind the claim". SMARD pads the current week
with rows that exist and are blank, so the window flags 2,161 hours of which only 2,114
carry a price. Chart and headline read the same filtered file, so they cannot describe
different periods while both looking right.

Three choices in the charts worth defending:

- **No dual-axis chart.** Comparing price against output over time is two stacked panels
  sharing one x axis, not two y-scales on one plot. A second scale invents whatever
  correlation its alignment happens to produce.
- **Hue carries renewable output, length carries price.** The quartile bars use an ordinal
  blue ramp, so the colour encodes the ordered variable and the bar encodes the measured
  one — two different facts, not the same fact twice.
- **Every palette was validated, not eyeballed** — lightness band, chroma floor,
  colour-vision separation and contrast, measured against the white surface the page
  renders on. The one colour below 3:1 is directly labelled, and every chart carries a
  table view beneath it so no value is reachable only by hovering.

**Rendered and looked at, not just linted.** Opening the page found four defects that no
test, type-check or palette validator could see: a euro sign inside a d3 number format,
which is invalid, so Vega threw mid-render and drew the axes with no bars at all; timestamps
that arrive from Parquet tagged `Etc/UTC` while holding Berlin wall-clock readings, which
would have shifted every point by an hour in a German reader's browser and mislabelled a
tooltip headed "Hour (Berlin)"; a trend line whose overlay markers do not inherit its colour
and so rendered blue on a blue scatter; and a rotated axis title taller than its own panel,
clipped to "Price (€/". The last step of the method is to open the thing and look at it,
because every one of those renders cleanly and silently.

## Continuous integration

Every push to `main` and every pull request runs [`.github/workflows/ci.yml`](.github/workflows/ci.yml)
on a clean Ubuntu machine. `uv sync --locked` installs from the lockfile rather than resolving,
so CI fails if `uv.lock` and `pyproject.toml` have drifted - the environment is the one that was
tested, not one that merely satisfies the same constraints.

| Step | What it would catch |
|---|---|
| `ruff check` | unused imports, shadowed names, mutable defaults, `S` security rules |
| `ruff format --check` | any file a contributor forgot to format |
| `mypy` (strict) | type errors — **the only place this runs**, see below |
| `pytest` | 138 unit tests, 99% line coverage |
| `dbt parse` | a broken `ref`, a missing macro, bad Jinja, malformed schema YAML |

`dbt parse` is preceded by `dbt deps`, because `dbt_packages/` is gitignored and a fresh
checkout has no `dbt_utils`. `package-lock.yml` is committed, so CI installs 1.4.1 and not
whatever the range resolves to today.

Two things worth saying plainly, because both are the kind of gap a green badge hides:

- **`mypy` cannot run on the machine this was written on.** Windows Smart App Control blocks the
  compiled extension it loads, so `make typecheck` fails locally with a DLL error that has
  nothing to do with the code. CI is not a second opinion on the type checking here. It is the
  only opinion. That is also why the Makefile calls every tool as `python -m <tool>` rather than
  through the generated `.exe` launchers.
- **CI does not build the dbt project, and that is a deliberate limit.** `dbt build` needs a
  warehouse, a token in CI and a slice of a daily serverless allowance. The spend itself is
  measurable - `system.billing.usage` reports it per day and per job - but the allowance it is
  spent against is not published, so there is no ratio to watch and no threshold to stop at. It already runs hourly in the scheduled Databricks job, against live
  data, with all 51 data tests - a stronger statement than a CI run against a dev schema would
  make. What CI adds is the half that needs no warehouse: `dbt parse` builds the manifest
  offline and exits 2 on a broken reference. So the badge means *the project is structurally
  valid and the Python is correct*. It does not mean the warehouse is healthy. The run log and
  the freshness tests answer that, and they answer it on a schedule rather than on a push.

Dependency updates arrive as Dependabot pull requests, monthly, for `uv` packages and GitHub
Actions alike. Each one runs the full pipeline above before it can be merged, which is the
point: a lockfile bump that breaks a lint rule or a type stub announces itself in the PR
instead of in the next push to `main`.

## Monitoring

Databricks already records, per task and to the minute, how long a run took and whether it
failed. None of that is rebuilt here. What it cannot record is what a run *brought in*, and
that turns out to be unobtainable from the warehouse too:

- **`load_id` cannot answer it.** Both loaders merge with `WHEN MATCHED THEN UPDATE SET *`,
  which overwrites `load_id` on every row it touches. So the column means "the run that last
  touched this row", and grouping bronze by it describes the newest load only — and stops
  describing even that one at the next run.
- **Delta's `numTargetRowsInserted` cannot either.** It is structurally near zero for SMARD,
  because SMARD pads the current week with null rows ahead of publication, so a newly
  published hour arrives as an *update* to a row that already exists.

So the one number that matters — a value appearing where there was none — is measured before
the merge and written to an append-only log.

| Where | What |
|---|---|
| `energy.monitoring.pipeline_runs` | one row per loader run: payloads fetched and missing, rows seen, and the five kinds each row fell into |
| `energy.monitoring.inspections` | measurements a person reads, with no pass/fail |
| `energy.monitoring.<test_name>` | the rows that failed a test, kept by `store_failures` so a 03:00 failure is still readable at 09:00 |
| `system.lakeflow.job_task_run_timeline` | duration and result state — read, never copied |

Each incoming row is sorted into exactly one of **inserted, retracted, published, revised,
unchanged** by a single `CASE`, so `rows_seen` equalling their sum is a property of the code's
shape rather than a coincidence — and a data test asserts it on every row ever logged. The
priority order puts a withdrawal ahead of a publication, because a row can lose one value
while gaining another and the withdrawal is the more alarming of the two.

### Inspections, and why they are not tests

A test is a number plus the sentence saying which values are unacceptable. Where that sentence
cannot be written honestly, the measurement belongs somewhere a person looks at it instead.

| Inspection | Value | Reads as |
|---|---|---|
| wind speed vs wind generation | **+0.85** | independent evidence the DWD hour shift and the weather join are right |
| sunshine vs solar generation | **+0.86** | the stronger of the two, because a wrongly imputed daytime zero would show here |
| wind+solar vs price | **−0.71** | the project question as one number, corroborating the quartile table from a different direction |
| net importing **hours** | **56%** | published beside the next row on purpose |
| net imports as share of **load** | **7%** | the first number alone reads as this one, and is wrong by a factor of eight |

The first two are a long way above anything a broken join would produce, so they could become
tests. What stops them today is that this is one 90-day window: a floor set from a single
observation is a guess wearing a threshold's clothing. After a month of scheduled runs there
will be a spread to set it from.

### Cost and runtime

Neither is in the repository, and one of them cannot be:

```sql
-- runtime and outcome, per task, current to the minute
SELECT task_key, period_start_time, period_end_time, result_state
FROM   system.lakeflow.job_task_run_timeline
WHERE  job_id = <job_id>;

-- spend, attributable to a job through usage_metadata
SELECT usage_date, sku_name, usage_unit, sum(usage_quantity)
FROM   system.billing.usage
GROUP  BY 1, 2, 3;   -- never sum across usage_unit: it adds compute DBU to egress GB
```

`system.billing.usage` lags by hours — on the first scheduled day, three runs had completed
with no billing rows for any of them. **It reports overspend; it cannot prevent it.** And the
Free Edition allowance is worse than hard to reach: there is no account console on Free
Edition, no Usage or Billing page anywhere in the workspace settings, and no figure in the
public documentation - only the statement that exceeding the quota stops compute for the rest
of the day, and in extreme cases the rest of the month. So consumption is measurable to three
decimal places, and the limit it approaches is not a number anyone outside Databricks holds.
The one failure that would stop this pipeline dead is still the one failure nothing here can
see coming - not now for want of an instrument, but for want of a published denominator.
Queries are documented here rather than modelled, so that a clone into a workspace without
system tables still builds.

## Limitations and next steps

- Eight weather stations stand in for the whole country, and they explain roughly 64–72%
  of the variation in national output. They are weather-service locations, not the places
  where wind and solar capacity actually sits.
- No land station measures the weather at an offshore wind farm.
- The weather arrives about 1.5 days behind, so the analysis window ends two days before
  today and the dashboard says so.
- National figures only: no per-region or per-bidding-zone breakdown, no CO₂ intensity,
  no forecasting. Those are v2 and v3.
