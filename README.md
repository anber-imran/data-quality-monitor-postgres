# Data Quality Monitor with PostgreSQL

[![Quality checks](https://github.com/anber-imran/data-quality-monitor-postgres/actions/workflows/check.yml/badge.svg)](https://github.com/anber-imran/data-quality-monitor-postgres/actions/workflows/check.yml)

**Every quiz score is valid. The class average just fell from 80 to 41. Should a tutor use this export?**

This Python monitor checks full CSV snapshots before downstream systems read them. PostgreSQL stores the decision, offending rows and baseline for each scan. When a batch fails, the trusted view keeps the last passing snapshot available with a live freshness flag.

[Run the demo](#quick-start) · [Investigate an alert](#investigate-an-alert) · [Validation rules](quality.py) · [SQL views](schema.sql) · [Tests](test_monitor.py)

## Quick start

With Docker and Compose v2 installed, run these commands from a terminal.

~~~sh
git clone https://github.com/anber-imran/data-quality-monitor-postgres.git
cd data-quality-monitor-postgres
docker compose up -d --build
docker compose run --rm monitor demo
~~~

Open [the dashboard](http://localhost:8081) and select **quiz-demo**. On a fresh database, expect six scans, two held batches and three quarantined rows. Expand a scan to compare its mean, baseline, violation counts and policy. The interface refreshes every 15 seconds.

| Synthetic delivery | Mean score | Decision | What happened |
|---|---:|---|---|
| Baselines 1–3 | 79, 80, 81 | Pass | Three accepted snapshots establish a median of 80 |
| Bad export | 80.06 on valid rows | Hold | Two rows share an ID and one score exceeds 100 |
| Grading bug | 41 | Hold | All 20 records pass individually. The mean fell 39 points |
| Recovery | 80 | Pass | A corrected snapshot replaces the previous trusted data |

The demo generates timestamps relative to the current clock. Stop with **docker compose down**. The named database volume preserves history.

## Investigate an alert

Open a SQL prompt with **docker compose exec db psql -U demo -d quality**.

~~~sql
SELECT batch, accepted, report->'alerts' AS alerts,
       report->'mean' AS actual, report->'baseline' AS reference
FROM scans WHERE feed = 'quiz-demo' ORDER BY id DESC LIMIT 6;

SELECT batch, ordinal, errors FROM quarantine
WHERE feed = 'quiz-demo' ORDER BY batch, ordinal;

SELECT batch, count(*), avg(score) FROM trusted
WHERE feed = 'quiz-demo' AND NOT expired GROUP BY batch;
~~~

The grading bug produces no quarantine rows because every individual score is legal. Check the source rubric, scoring units and cohort composition before changing a threshold. A real change in performance can also trigger this alert. Submit corrections under a new batch ID to keep the evidence intact.

## Scan a CSV

~~~sh
docker compose run --rm monitor scan --feed example --batch export-001 --file /input/incident.csv
~~~

The [included fixture](input/incident.csv) deliberately fails with stale data and invalid records. The CLI writes a JSON report and exits with **2** for held batches and **0** for passing batches. Treat other failures as operational errors. Run **docker compose run --rm monitor report** or open [/reports](http://localhost:8081/reports) for the latest 100 scans across all feeds.

Place another synthetic CSV in the input directory and change the filename and batch ID. Use UTF-8 and this exact column order. Use current timestamps for a passing example.

~~~csv
attempt_id,learner_id,score,submitted_at
a1,l1,84,2025-01-01T10:00:00Z
~~~

Call scan once per delivery from a scheduler or ingestion job. The web server displays reports. It does not watch the input folder.

## Decision rules

| Check | Default behavior |
|---|---|
| Schema | Hold empty files, unexpected headers, malformed CSV and invalid encoding |
| Identity | Require both IDs. Quarantine all occurrences of duplicate attempt IDs within a snapshot |
| Score | Require an integer from 0 through 100 |
| Time | Require a timezone. Reject future records. Hold when the newest valid event is over 60 minutes old |
| Volume | Hold when total rows differ from the baseline median by more than 30% |
| Score drift | Hold a mean shift of at least 15 points from the median of historical means |

The baseline uses up to five previous passing snapshots for the same feed, ordered by ingestion. Volume needs three prior passes. Score comparisons need three qualifying historical snapshots and at least ten valid scores in each qualifying snapshot and the current batch. During warm-up, schema, row and freshness checks still apply.

### Storage and replay

~~~mermaid
flowchart LR
    A[CSV snapshot] --> B[Python validation]
    B --> C[(PostgreSQL scans and records)]
    C --> D[Dashboard and JSON reports]
    C --> E[Quarantine view]
    C --> F[Latest passing snapshot per feed]
~~~

- A transaction-scoped advisory lock serializes scans per feed. The report and rows commit together. A failed database write rolls back both.
- Reusing a feed and batch ID with identical bytes returns the original decision. Changed bytes under the same ID raise an error. Use a new ID for a fresh evaluation.
- A held snapshot never becomes the baseline. Malformed files may have no parseable rows. Keep original files separately for forensic review.
- The accepted flag records the scan-time decision. The expired flag changes as time passes. Consumers should filter on **NOT expired** and check for missing feeds.

## Verification and limits

~~~sh
python -m unittest -v
docker compose run --rm -e RUN_DB_TESTS=1 --entrypoint python monitor -B -m unittest -v
~~~

The first command runs the standard-library checks on Python 3.12 and skips the database test. The second includes an isolated PostgreSQL transaction. [GitHub Actions](.github/workflows/check.yml) also checks the CLI exit code, the dashboard, JSON responses and trusted row count.

This project assumes complete snapshots arrive in order. A late backfill with a new batch ID could replace a newer snapshot. Use a separate feed for backfills. The mean check can miss distribution changes that preserve the average. The thresholds are illustrative and need calibration for each cohort.

Files are processed in memory. PostgreSQL retains normalized row values, including rejected data. Use synthetic inputs only. The local dashboard has no authentication and the Compose credentials are for development.
