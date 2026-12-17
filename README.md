# CRM Lifecycle ETL Pipeline

A beginner-friendly, modular Python + Pandas + SQLite ETL pipeline built for a B2B subscription software CRM. Every nightly run extracts raw CRM exports, validates and normalizes fields, deduplicates leads across parent and child tables, computes a recency-weighted activity score, classifies every clean lead into a single lifecycle stage, routes every clean lead to exactly one of nine operational teams, and loads an idempotent SQLite warehouse alongside team queue CSVs and a quarantine rejects file.

## Project Structure

```text
.
├── data/
│   └── raw/                  # Immutable source CSVs (leads, activities, opportunities, orders, tickets)
├── docs/
│   ├── lifecycle_design.md   # Lifecycle stages, entry criteria, precedence, team mapping, business questions
│   └── decisions.md          # Technical decisions, data quality findings, and actual SQL analytics results
├── logs/
│   └── etl_pipeline.log      # Timestamped ETL execution log
├── output/
│   ├── crm_warehouse.db      # Relational SQLite warehouse (PKs, FKs, indexes)
│   ├── inside_sales.csv      # 9 team-specific queue CSV files (always generated, even if empty)
│   ├── enterprise_sales.csv
│   ├── onboarding.csv
│   ├── service.csv
│   ├── renewals.csv
│   ├── win_back.csv
│   ├── account_management.csv
│   ├── marketing_nurture.csv
│   ├── reactivation.csv
│   └── rejects.csv           # Quarantined invalid, duplicate, future-dated, and orphan records
├── sql/
│   └── analytics.sql         # 5 business analytics queries
├── src/
│   ├── config.py             # Configurable weights, recency multipliers, thresholds, mappings, teams
│   ├── extract.py            # Raw CSV ingestion and schema validation
│   ├── clean.py              # Cleaning, normalization, deduplication, child remapping, quarantine
│   ├── scoring.py            # Activity-based lead scoring with recency decay
│   ├── lifecycle.py          # Deterministic lifecycle stage classification
│   ├── routing.py            # 9-team routing, priority assignment, and human-readable reasons
│   ├── load.py               # Idempotent SQLite loading and CSV queue/reject exports
│   └── main.py               # CLI entry point (--as-of)
├── tests/
│   ├── test_clean.py
│   ├── test_scoring_lifecycle_routing.py
│   └── test_pipeline_e2e.py
├── pyproject.toml            # Pytest configuration
├── requirements.txt
└── README.md
```

## Setup & Installation

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Execution Commands

Run the full ETL pipeline with the default as-of date (`2026-11-16`):

```bash
python -m src.main --as-of 2026-11-16
```

Run for a different as-of date:

```bash
python -m src.main --as-of 2026-12-01
```

Run the automated test suite:

```bash
pytest -v
```

Run the SQL analytics queries against the loaded SQLite warehouse:

```bash
sqlite3 -header -column output/crm_warehouse.db < sql/analytics.sql
```

## Outputs Generated

1. **SQLite Warehouse (`output/crm_warehouse.db`)**
   - `leads`, `activities`, `opportunities`, `orders`, `tickets`
   - `lifecycle_classifications`, `team_assignments` (1-to-1 with `leads` via `PRIMARY KEY (lead_id)`)
   - `rejected_records`, `etl_run_logs`
2. **Team Queue CSVs (`output/`)**
   - `inside_sales.csv` (34 leads)
   - `enterprise_sales.csv` (15 leads)
   - `onboarding.csv` (14 leads)
   - `service.csv` (12 leads)
   - `renewals.csv` (8 leads)
   - `win_back.csv` (18 leads)
   - `account_management.csv` (10 leads)
   - `marketing_nurture.csv` (94 leads)
   - `reactivation.csv` (35 leads)
3. **Quarantined Rejects (`output/rejects.csv`)**
   - Contains 43 rejected records (19 from `leads`, 21 from `activities`, 2 from `orders`, 1 from `tickets`) with `as_of_date`, `source_table`, `record_id`, `lead_id`, `rejection_reason`, and `raw_payload`.
4. **Execution Logs (`logs/etl_pipeline.log` & `etl_run_logs` SQLite table)**
   - Records row counts, lifecycle distribution, team counts, and runtime duration.

## Observed Run Summary (`--as-of 2026-11-16`)

- **Clean Records Loaded:** 240 leads, 942 activities, 99 opportunities, 66 orders, 81 tickets
- **Duplicates Mapped:** 10 duplicate lead IDs (`L9000`–`L9009`) remapped to canonical lead IDs across child tables and quarantined in `rejected_records`
- **Tests:** 11 passed (`pytest -v`)
