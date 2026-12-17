# Technical Decisions, Data Quality Findings & Actual Results

## 1. Raw Data Profiling Findings

Inspection of the five raw CSV files revealed the following data quality issues that drove the cleaning design:

1. **`leads.csv` (259 raw rows -> 240 clean, 19 rejected):**
   - **Missing emails (5 rows):** `L8000`–`L8004` (`Anon Visitor0..4`) have blank `email`, `company`, `industry`, and `country`. Quarantined with `"Missing email address"`.
   - **Invalid emails (4 rows):** `L8500` (`john.doe@@mail.com`), `L8501` (`no-at-sign.com`), `L8502` (`a@b`), `L8503` (`x y@z.com`). Quarantined with `"Invalid email format"`.
   - **Duplicate leads (10 rows):** `L9000`–`L9009` match `L0027`, `L0050`, `L0064`, `L0084`, `L0097`, `L0133`, `L0134`, `L0150`, `L0189`, `L0211` on case-normalized/trimmed email.
   - **Placeholder phones (66 rows):** Phone value `"12345"` appears across 66 valid leads; cleared to `NULL` while preserving the lead.
   - **Inconsistent country & status casing:** Countries (`IN`/`india`/`India`, `US`/`USA`/`United States`, `UK`/`United Kingdom`) and statuses (`new`/`NEW`/`New`, `qualified`/`QUALIFIED`, etc.) standardized via canonical lookup maps in `src/config.py`.
   - **Mixed date formats:** `YYYY-MM-DD`, `DD/MM/YYYY` (e.g., `21/12/2025`), and `DD-Mon-YYYY` (e.g., `30-Mar-2026`).

2. **`activities.csv` (963 raw rows -> 942 clean, 21 rejected):**
   - **Duplicate `activity_id` (6 rows):** Exact duplicates of `A00317`, `A00586`, `A00646`, `A00725`, `A00791`, `A00816`. Quarantined so scores are not double-counted.
   - **Future activity dates (4 rows):** `A00954` (`2026-12-23`), `A00955` (`2026-12-01`), `A00956` (`2026-12-18`), `A00957` (`2026-11-26`) are after `as_of_date = 2026-11-16`. Quarantined.
   - **Orphan lead IDs (6 rows):** `A00948`–`A00953` reference `L7771`–`L7776`, which do not exist in `leads.csv`.
   - **Activities for rejected leads (5 rows):** `A00943`–`A00947` reference `L8000`–`L8004` (rejected for missing email). Quarantined with `"Parent lead rejected"`.
   - **Duplicate-lead activities remapped (20 rows):** `A00923`–`A00942` reference `L9000`–`L9009` and are remapped onto canonical `L0xxx` lead IDs (for example, remapping `L9004` -> `L0027` and `L9005` -> `L0084` updates their recent activity timestamps and rescues them from `Dormant` to active `Lead`).

3. **`opportunities.csv` (99 raw rows -> 99 clean, 0 rejected):**
   - Currency strings (`"$60,000"`) parsed into numeric floats; `close_date` permitted in the future because open deals hold expected close dates.

4. **`orders.csv` (68 raw rows -> 66 clean, 2 rejected):**
   - **Orphan lead IDs (2 rows):** `O00067` (`L7771`) and `O00068` (`L7772`) quarantined.
   - Currency strings (`"$24,000"`) parsed into numeric floats; `contract_end_date` validated `>= order_date`.

5. **`tickets.csv` (82 raw rows -> 81 clean, 1 rejected):**
   - **Orphan lead ID (1 row):** `T00082` (`L7773`) quarantined.

---

## 2. Key Technical Decisions

1. **Deduplication Strategy (`src/clean.py`):**
   - Leads are grouped by normalized email (`strip().lower()`).
   - Within each duplicate group, the canonical record is chosen deterministically by `(created_date ASC, completeness_score DESC, lead_id ASC)`.
   - Any non-null optional attributes on duplicates (`phone`, `company`, `company_size`, `industry`, `country`, `owner`) are coalesced onto missing fields on the canonical lead.
   - A `duplicate_lead_map` remaps all child records (`activities`, `opportunities`, `orders`, `tickets`) to the canonical `lead_id`, while the duplicate lead row is quarantined in `rejected_records`.

2. **Mixed Date Parsing (`DD/MM/YYYY` vs `MM/DD/YYYY`):**
   - Inspection of slash-formatted dates across all 5 CSVs confirmed unambiguous `DD/MM/YYYY` values such as `21/12/2025`, `25/05/2026`, `30/10/2027`, and `22/02/2027`. `parse_mixed_date` parses `%Y-%m-%d`, `%d/%m/%Y`, and `%d-%b-%Y` and standardizes all stored dates to ISO `YYYY-MM-DD`.

3. **Zero Silent Drops (`rejected_records` + `rejects.csv`):**
   - Every invalid, duplicate, future-dated, or orphan row is captured with `as_of_date`, `source_table`, `record_id`, `lead_id`, `rejection_reason`, and serialized `raw_payload` JSON.

4. **Idempotent SQLite Warehouse (`src/load.py`):**
   - Snapshot tables (`leads`, `activities`, `opportunities`, `orders`, `tickets`, `lifecycle_classifications`, `team_assignments`) are cleared in FK-safe order and reloaded inside a single transaction (`PRAGMA foreign_keys = ON`).
   - `rejected_records` clears rows matching `as_of_date` before inserting, so rerunning `--as-of 2026-11-16` produces identical counts across all warehouse tables and CSV exports, while `etl_run_logs` preserves an audit trail of every execution.
   - `lead_id` is `PRIMARY KEY` on both `lifecycle_classifications` and `team_assignments`, enforcing 1 stage and 1 team per clean lead at the database schema level.

---

## 3. Actual SQL Analytics Results (`--as-of 2026-11-16`)

Executed from `sql/analytics.sql` against `output/crm_warehouse.db`:

### Query 1: Number of Leads by Lifecycle Stage

| lifecycle_stage | lead_count | pct_of_clean_leads | avg_lead_score |
|---|---:|---:|---:|
| Lead | 63 | 26.25% | 5.16 |
| MQL | 31 | 12.92% | 71.37 |
| SQL | 26 | 10.83% | 114.82 |
| Opportunity | 23 | 9.58% | 115.14 |
| Churned | 18 | 7.50% | 18.81 |
| Lost / Disqualified | 18 | 7.50% | 8.83 |
| Dormant | 17 | 7.08% | 1.02 |
| Onboarding | 14 | 5.83% | 22.61 |
| At-Risk | 12 | 5.00% | 18.57 |
| Active Customer | 10 | 4.17% | 20.87 |
| Renewal Window | 8 | 3.33% | 25.85 |

### Query 2: Team Workload by Team and Priority

| team_owner | priority | assigned_leads |
|---|---|---:|
| Account Management | High | 4 |
| Account Management | Medium | 6 |
| Customer Success (Onboarding) | High | 11 |
| Customer Success (Onboarding) | Medium | 3 |
| Enterprise Sales | High | 15 |
| Inside Sales | High | 32 |
| Inside Sales | Medium | 2 |
| Marketing Nurture | Medium | 16 |
| Marketing Nurture | Low | 78 |
| Reactivation | Medium | 5 |
| Reactivation | Low | 30 |
| Renewals | High | 7 |
| Renewals | Medium | 1 |
| Service | High | 4 |
| Service | Medium | 8 |
| Win-back | High | 4 |
| Win-back | Medium | 14 |

### Query 3: Customer Lifetime Value (CLV) for Customers in the Renewal Window (0–60 Days)

| lead_id | company | country | order_count | clv | latest_contract_end_date | days_to_renewal | lifecycle_stage | team_owner | priority |
|---|---|---|---:|---:|---|---:|---|---|---|
| L0019 | North Logistics 22 | USA | 1 | 120000.0 | 2026-12-25 | 39 | Renewal Window | Renewals | High |
| L0175 | Summit Labs 79 | UK | 1 | 60000.0 | 2026-11-28 | 12 | At-Risk | Service | High |
| L0139 | Apex Foods 36 | USA | 1 | 60000.0 | 2026-12-15 | 29 | At-Risk | Service | High |
| L0031 | Zen Health 58 | India | 1 | 60000.0 | 2027-01-03 | 48 | Renewal Window | Renewals | High |
| L0021 | Orbit Foods 7 | USA | 1 | 60000.0 | 2027-01-04 | 49 | Renewal Window | Renewals | High |
| L0093 | Bright Mobility 56 | India | 1 | 12000.0 | 2026-11-23 | 7 | Renewal Window | Renewals | High |
| L0121 | Nova Retail 97 | USA | 1 | 12000.0 | 2026-11-23 | 7 | Renewal Window | Renewals | High |
| L0138 | Pioneer Logistics 62 | USA | 1 | 12000.0 | 2026-11-24 | 8 | At-Risk | Service | Medium |
| L0212 | Apex Studio 70 | UK | 1 | 12000.0 | 2026-12-26 | 40 | Renewal Window | Renewals | Medium |
| L0066 | Bright Logistics 28 | India | 1 | 5000.0 | 2026-11-22 | 6 | Renewal Window | Renewals | High |
| L0174 | Bright Systems 74 | India | 1 | 5000.0 | 2026-11-27 | 11 | Renewal Window | Renewals | High |
| L0123 | North Finance 65 | UK | 1 | 5000.0 | 2026-12-21 | 35 | At-Risk | Service | High |

### Query 4: Lead Source with the Best Share of SQL-or-Better

| source | total_clean_leads | sql_or_better_leads | sql_or_better_pct |
|---|---:|---:|---:|
| **Paid Search** | 34 | 19 | **55.88%** |
| Trade Show | 30 | 16 | 53.33% |
| Referral | 34 | 17 | 50.00% |
| Website | 40 | 19 | 47.50% |
| Webinar | 34 | 15 | 44.12% |
| Outbound | 32 | 12 | 37.50% |
| Partner | 36 | 13 | 36.11% |

### Query 5: High-Severity Open-Ticket Customers Ranked by Customer Value

| lead_id | company | ticket_id | ticket_status | severity | opened_date | clv | latest_contract_end_date | lifecycle_stage | team_owner | priority |
|---|---|---|---:|---|---|---|---|---|---|---|
| L0118 | Pioneer Finance 91 | T00042 | Open | High | 2026-11-11 | 120000.0 | 2027-11-10 | At-Risk | Service | High |
| L0175 | Summit Labs 79 | T00065 | Open | High | 2026-11-06 | 60000.0 | 2026-11-28 | At-Risk | Service | High |
| L0139 | Apex Foods 36 | T00053 | Escalated | High | 2026-11-11 | 60000.0 | 2026-12-15 | At-Risk | Service | High |
| L0228 | Apex Health 48 | T00079 | Escalated | High | 2026-11-11 | 24000.0 | 2026-08-03 | Churned | Win-back | Medium |
| L0133 | Cedar Studio 72 | T00049 | Escalated | High | 2026-11-09 | 12000.0 | 2026-09-07 | Churned | Win-back | Medium |
| L0037 | Pioneer Logistics 58 | T00017 | Open | High | 2026-11-09 | 5000.0 | 2026-02-21 | Churned | Win-back | Medium |
| L0123 | North Finance 65 | T00044 | Open | High | 2026-11-14 | 5000.0 | 2026-12-21 | At-Risk | Service | High |
