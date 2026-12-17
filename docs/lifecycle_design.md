# Lifecycle Design & Team Routing Specification

## 1. Overview

Every clean lead in `leads` is classified into **exactly one** lifecycle stage and routed to **exactly one** of the nine CRM teams as of the configured `--as-of` date (default `2026-11-16`). All stages and rules are derived strictly from the five supplied CSVs (`leads.csv`, `activities.csv`, `opportunities.csv`, `orders.csv`, `tickets.csv`).

---

## 2. Lead Scoring Model (`src/scoring.py`, `src/config.py`)

Each valid activity on or before `as_of_date` contributes:

$$\text{Activity Points} = \text{Base Weight} \times \text{Recency Multiplier}$$

### Base Activity Weights & Reasoning

| Activity Type | Weight | Reasoning |
|---|---:|---|
| `email_open` | 3 | Passive awareness signal; confirms valid inbox engagement with minimal buying intent. |
| `web_visit` | 5 | Active inbound browsing; indicates product curiosity/research. |
| `form_submit` | 12 | Explicit conversion event (whitepaper, webinar, contact form); clear MQL signal. |
| `call` | 15 | Direct two-way conversation with sales/SDR; validates problem fit. |
| `meeting` | 20 | Scheduled live discovery or evaluation meeting; strong mid-funnel commitment. |
| `demo_request` | 30 | Highest direct buying intent signal; prospect explicitly requested a product demo. |

### Recency Multipliers

| Days Since Activity (`as_of - activity_date`) | Multiplier | Reasoning |
|---|---:|---|
| `0 – 14` days | `1.5x` | Hot/active buyer behavior right now. |
| `15 – 30` days | `1.2x` | Recent engagement within the current month. |
| `31 – 60` days | `1.0x` | Baseline score with no boost or decay. |
| `61 – 90` days | `0.6x` | Cooling engagement; requires re-engagement. |
| `> 90` days | `0.3x` | Stale historical touchpoint; retained with heavy decay. |

---

## 3. Lifecycle Stages, Precedence, and Team Ownership

When a lead satisfies multiple conditions (for example, an active customer in the renewal window who also has an open support ticket), **strict top-to-bottom precedence** resolves the conflict deterministically in `src/lifecycle.py`:

| Precedence | Lifecycle Stage | Entry Criteria (Using Supplied CRM Fields) | Team Owner | Priority Rules |
|---:|---|---|---|---|
| 1 | **Churned** | Paid customer (`orders` count > 0) AND latest `contract_end_date < as_of_date` | **Win-back** | `High` if CLV >= \$50,000 else `Medium` |
| 2 | **At-Risk** | Active paid customer (`latest_contract_end_date >= as_of_date`) AND ≥ 1 ticket in `Open`, `Pending`, or `Escalated` | **Service** | `High` if highest unresolved severity is `High` or status is `Escalated`, else `Medium` |
| 3 | **Renewal Window** | Active paid customer with `0 <= (latest_contract_end_date - as_of_date) <= 60` days and no unresolved tickets | **Renewals** | `High` if `<= 30` days to renewal or CLV >= \$50,000, else `Medium` |
| 4 | **Onboarding** | Active paid customer (`> 60` days to contract end) AND `(as_of_date - latest_order_date) <= 30` days and no unresolved tickets | **Customer Success (Onboarding)** | `High` if order within `<= 14` days or CLV >= \$50,000, else `Medium` |
| 5 | **Active Customer** | Active paid customer (`> 60` days to end, `> 30` days since latest order, no unresolved tickets) | **Account Management** | `High` if CLV >= \$50,000 else `Medium` |
| 6 | **Opportunity** | Non-customer (no orders), status not `Lost`/`Disqualified`, AND open opportunity (`Qualification`, `Proposal`, `Negotiation`) | **Enterprise Sales** / **Inside Sales** | `High` if stage is `Negotiation`, opp >= \$50,000, or score >= 100; else `Medium` |
| 7 | **SQL** | Non-customer, no open opp, AND (`lead_status == 'Qualified'` OR (`has_sales_touch` AND `lead_score >= 70.0`)) | **Enterprise Sales** / **Inside Sales** | `High` if score >= 100 or `has_demo_request`; else `Medium` |
| 8 | **Lost / Disqualified** | Non-customer, no open opp, AND `lead_status IN ('Lost', 'Disqualified')` | **Reactivation** | `Medium` if `Closed Lost` opp and `company_size >= 250`; else `Low` |
| 9 | **Dormant** | Non-customer, not Lost/Disqualified, AND (`days_since_last_activity > 90` OR (`activity_count == 0` AND `days_since_created > 60`)) | **Reactivation** | `Low` |
| 10 | **MQL** | Non-customer not matched above AND (`lead_status == 'Working'` OR `lead_score >= 40.0`) | **Marketing Nurture** | `Medium` if `lead_score >= 70.0` else `Low` |
| 11 | **Lead** | Remaining active early-stage leads | **Marketing Nurture** | `Low` |

### Enterprise Sales vs. Inside Sales Split

For **Opportunity** and **SQL** stages:
- **Enterprise Sales:** `company_size >= 500` OR `max_open_opp_amount >= $50,000`
- **Inside Sales:** All remaining SMB/mid-market SQL and Opportunity leads (`company_size < 500` and `max_open_opp_amount < $50,000`)

### SQL-or-Better Definition

For funnel conversion reporting (`is_sql_or_better = 1`), stages at or past Sales Qualification are:
`SQL`, `Opportunity`, `Onboarding`, `At-Risk`, `Renewal Window`, `Active Customer`, and `Churned`.

---

## 4. Business Assumptions & Questions to Confirm with Stakeholders

### Key Business Assumptions
1. **Contract Churn vs. Support Overlap:** Expired contracts (`contract_end_date < as_of_date`) are classified as `Churned` and routed to `Win-back` even if a support ticket remains open (5 accounts in the dataset), assuming win-back must first re-establish a valid subscription.
2. **At-Risk Precedence over Renewals/Onboarding:** Active customers with unresolved tickets (`Open`, `Pending`, `Escalated`) are held by `Service` before `Renewals` or `Onboarding` pitches, so support blockers are resolved prior to commercial outreach.
3. **Renewal & Onboarding Windows:** Renewal outreach begins 60 days prior to `contract_end_date`; onboarding covers the first 30 days after `order_date`.
4. **Placeholder Phones (`12345`):** 66 leads contain dummy phone `12345`. We treat missing/placeholder phone numbers as `NULL` rather than rejecting valid email leads, assuming email is the primary contact identifier.

### Questions to Confirm with the Business Team
1. Should `Low`-severity `Pending` tickets during the first 30 days of **Onboarding** remain with `Customer Success (Onboarding)` rather than routing to `Service`?
2. Should `Lost` prospects with `Closed Lost` opportunities (who never purchased) go to **Win-back** alongside churned customers, or stay in **Reactivation** as implemented?
3. When `company_size` is missing on a `Qualified` lead with no opportunity yet (e.g., `L0088`), should it default to `Inside Sales` (current behavior) or be enriched/held for SDR triage?
4. Should high-scoring `MQL`s (`lead_score >= 70`) without a `call`/`meeting`/`demo_request` be routed directly to `Inside Sales` SDRs instead of staying in `Marketing Nurture`?
5. What exact contract renewal window (30, 60, or 90 days) and dormant inactivity cutoff (60 or 90 days) match the sales SLA?
