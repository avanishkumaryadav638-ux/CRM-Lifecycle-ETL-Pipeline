"""SQLite warehouse loading and CSV queue export module."""

import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd

from src.clean import CleanCRMData
from src.config import TEAM_QUEUE_FILENAMES, TEAMS

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS leads (
    lead_id TEXT PRIMARY KEY,
    first_name TEXT,
    last_name TEXT,
    email TEXT NOT NULL UNIQUE,
    phone TEXT,
    company TEXT,
    company_size INTEGER,
    industry TEXT,
    country TEXT,
    source TEXT,
    lead_status TEXT NOT NULL,
    created_date TEXT NOT NULL,
    owner TEXT
);

CREATE TABLE IF NOT EXISTS activities (
    activity_id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL,
    activity_type TEXT NOT NULL,
    activity_date TEXT NOT NULL,
    FOREIGN KEY (lead_id) REFERENCES leads(lead_id)
);

CREATE TABLE IF NOT EXISTS opportunities (
    opp_id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    amount REAL NOT NULL,
    close_date TEXT NOT NULL,
    FOREIGN KEY (lead_id) REFERENCES leads(lead_id)
);

CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL,
    order_date TEXT NOT NULL,
    amount REAL NOT NULL,
    contract_end_date TEXT NOT NULL,
    FOREIGN KEY (lead_id) REFERENCES leads(lead_id)
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
    lead_id TEXT NOT NULL,
    opened_date TEXT NOT NULL,
    status TEXT NOT NULL,
    severity TEXT NOT NULL,
    FOREIGN KEY (lead_id) REFERENCES leads(lead_id)
);

CREATE TABLE IF NOT EXISTS lifecycle_classifications (
    lead_id TEXT PRIMARY KEY,
    as_of_date TEXT NOT NULL,
    lead_score REAL NOT NULL,
    activity_count INTEGER NOT NULL,
    last_activity_date TEXT,
    lifecycle_stage TEXT NOT NULL,
    is_sql_or_better INTEGER NOT NULL,
    classification_reason TEXT NOT NULL,
    FOREIGN KEY (lead_id) REFERENCES leads(lead_id)
);

CREATE TABLE IF NOT EXISTS team_assignments (
    lead_id TEXT PRIMARY KEY,
    as_of_date TEXT NOT NULL,
    team_owner TEXT NOT NULL,
    priority TEXT NOT NULL,
    routing_reason TEXT NOT NULL,
    FOREIGN KEY (lead_id) REFERENCES leads(lead_id)
);

CREATE TABLE IF NOT EXISTS rejected_records (
    reject_id INTEGER PRIMARY KEY AUTOINCREMENT,
    as_of_date TEXT NOT NULL,
    source_table TEXT NOT NULL,
    record_id TEXT,
    lead_id TEXT,
    rejection_reason TEXT NOT NULL,
    raw_payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS etl_run_logs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_timestamp TEXT NOT NULL,
    as_of_date TEXT NOT NULL,
    status TEXT NOT NULL,
    raw_leads_count INTEGER NOT NULL,
    clean_leads_count INTEGER NOT NULL,
    clean_activities_count INTEGER NOT NULL,
    clean_opportunities_count INTEGER NOT NULL,
    clean_orders_count INTEGER NOT NULL,
    clean_tickets_count INTEGER NOT NULL,
    rejected_records_count INTEGER NOT NULL,
    duration_ms INTEGER NOT NULL,
    notes TEXT
);

CREATE INDEX IF NOT EXISTS idx_leads_source ON leads(source);
CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(lead_status);
CREATE INDEX IF NOT EXISTS idx_activities_lead ON activities(lead_id);
CREATE INDEX IF NOT EXISTS idx_opportunities_lead ON opportunities(lead_id);
CREATE INDEX IF NOT EXISTS idx_orders_lead ON orders(lead_id);
CREATE INDEX IF NOT EXISTS idx_orders_contract_end ON orders(contract_end_date);
CREATE INDEX IF NOT EXISTS idx_tickets_lead ON tickets(lead_id);
CREATE INDEX IF NOT EXISTS idx_tickets_status_sev ON tickets(status, severity);
CREATE INDEX IF NOT EXISTS idx_lifecycle_stage ON lifecycle_classifications(lifecycle_stage);
CREATE INDEX IF NOT EXISTS idx_team_owner_priority ON team_assignments(team_owner, priority);
CREATE INDEX IF NOT EXISTS idx_rejects_as_of ON rejected_records(as_of_date, source_table);
"""

QUEUE_COLUMNS: List[str] = [
    "lead_id",
    "company",
    "contact_name",
    "email",
    "phone",
    "country",
    "source",
    "lifecycle_stage",
    "lead_score",
    "priority",
    "team_owner",
    "routing_reason",
    "as_of_date",
]

PRIORITY_SORT_ORDER = {"High": 0, "Medium": 1, "Low": 2}


def _to_sql_records(df: pd.DataFrame, columns: List[str]) -> List[tuple]:
    """Convert a DataFrame to SQLite-safe tuples (NaN/pd.NA -> None)."""
    if df.empty:
        return []
    sub = df[columns].copy()
    records = []
    for row in sub.itertuples(index=False, name=None):
        clean_row = tuple(None if pd.isna(v) else v for v in row)
        records.append(clean_row)
    return records


def init_warehouse(conn: sqlite3.Connection) -> None:
    """Create warehouse tables and indexes if they do not exist."""
    conn.executescript(SCHEMA_SQL)


def load_warehouse(
    db_path: Path,
    clean_data: CleanCRMData,
    routed_df: pd.DataFrame,
    as_of_date: date,
    duration_ms: int,
    notes: str = "",
) -> None:
    """Idempotently load cleaned tables, classifications, routing, rejects, and logs."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    as_of_str = as_of_date.isoformat()

    conn = sqlite3.connect(db_path)
    try:
        init_warehouse(conn)
        with conn:
            conn.execute("PRAGMA foreign_keys = ON;")

            # Clear snapshot tables in FK-safe order for idempotent reload
            for table in (
                "team_assignments",
                "lifecycle_classifications",
                "tickets",
                "orders",
                "opportunities",
                "activities",
                "leads",
            ):
                conn.execute(f"DELETE FROM {table};")

            # Remove prior rejects for this as_of_date so reruns never duplicate rejects
            conn.execute(
                "DELETE FROM rejected_records WHERE as_of_date = ?;", (as_of_str,)
            )

            lead_cols = [
                "lead_id",
                "first_name",
                "last_name",
                "email",
                "phone",
                "company",
                "company_size",
                "industry",
                "country",
                "source",
                "lead_status",
                "created_date",
                "owner",
            ]
            conn.executemany(
                f"INSERT INTO leads ({', '.join(lead_cols)}) "
                f"VALUES ({', '.join(['?'] * len(lead_cols))});",
                _to_sql_records(clean_data.leads, lead_cols),
            )

            act_cols = ["activity_id", "lead_id", "activity_type", "activity_date"]
            conn.executemany(
                f"INSERT INTO activities ({', '.join(act_cols)}) "
                f"VALUES ({', '.join(['?'] * len(act_cols))});",
                _to_sql_records(clean_data.activities, act_cols),
            )

            opp_cols = ["opp_id", "lead_id", "stage", "amount", "close_date"]
            conn.executemany(
                f"INSERT INTO opportunities ({', '.join(opp_cols)}) "
                f"VALUES ({', '.join(['?'] * len(opp_cols))});",
                _to_sql_records(clean_data.opportunities, opp_cols),
            )

            order_cols = [
                "order_id",
                "lead_id",
                "order_date",
                "amount",
                "contract_end_date",
            ]
            conn.executemany(
                f"INSERT INTO orders ({', '.join(order_cols)}) "
                f"VALUES ({', '.join(['?'] * len(order_cols))});",
                _to_sql_records(clean_data.orders, order_cols),
            )

            ticket_cols = ["ticket_id", "lead_id", "opened_date", "status", "severity"]
            conn.executemany(
                f"INSERT INTO tickets ({', '.join(ticket_cols)}) "
                f"VALUES ({', '.join(['?'] * len(ticket_cols))});",
                _to_sql_records(clean_data.tickets, ticket_cols),
            )

            if not routed_df.empty:
                lc_df = routed_df.copy()
                lc_df["as_of_date"] = as_of_str
                lc_df["is_sql_or_better"] = lc_df["is_sql_or_better"].astype(int)
                lc_cols = [
                    "lead_id",
                    "as_of_date",
                    "lead_score",
                    "activity_count",
                    "last_activity_date",
                    "lifecycle_stage",
                    "is_sql_or_better",
                    "classification_reason",
                ]
                conn.executemany(
                    f"INSERT INTO lifecycle_classifications ({', '.join(lc_cols)}) "
                    f"VALUES ({', '.join(['?'] * len(lc_cols))});",
                    _to_sql_records(lc_df, lc_cols),
                )

                ta_cols = [
                    "lead_id",
                    "as_of_date",
                    "team_owner",
                    "priority",
                    "routing_reason",
                ]
                conn.executemany(
                    f"INSERT INTO team_assignments ({', '.join(ta_cols)}) "
                    f"VALUES ({', '.join(['?'] * len(ta_cols))});",
                    _to_sql_records(lc_df, ta_cols),
                )

            if not clean_data.rejected_records.empty:
                rej_df = clean_data.rejected_records.copy()
                rej_df["as_of_date"] = as_of_str
                rej_cols = [
                    "as_of_date",
                    "source_table",
                    "record_id",
                    "lead_id",
                    "rejection_reason",
                    "raw_payload",
                ]
                conn.executemany(
                    f"INSERT INTO rejected_records ({', '.join(rej_cols)}) "
                    f"VALUES ({', '.join(['?'] * len(rej_cols))});",
                    _to_sql_records(rej_df, rej_cols),
                )

            stats = clean_data.cleaning_stats
            conn.execute(
                """
                INSERT INTO etl_run_logs (
                    run_timestamp, as_of_date, status,
                    raw_leads_count, clean_leads_count,
                    clean_activities_count, clean_opportunities_count,
                    clean_orders_count, clean_tickets_count,
                    rejected_records_count, duration_ms, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    datetime.now(timezone.utc).isoformat(),
                    as_of_str,
                    "SUCCESS",
                    stats["raw_leads"],
                    stats["clean_leads"],
                    stats["clean_activities"],
                    stats["clean_opportunities"],
                    stats["clean_orders"],
                    stats["clean_tickets"],
                    stats["total_rejected"],
                    duration_ms,
                    notes,
                ),
            )
    finally:
        conn.close()


def export_team_queues(
    routed_df: pd.DataFrame,
    queues_dir: Path,
    as_of_date: date,
) -> Dict[str, int]:
    """Export 9 team queue CSV files (including empty files when a team has 0 leads)."""
    queues_dir.mkdir(parents=True, exist_ok=True)
    as_of_str = as_of_date.isoformat()

    if routed_df.empty:
        prepared = pd.DataFrame(columns=QUEUE_COLUMNS)
    else:
        prepared = routed_df.copy()
        first = prepared["first_name"].fillna("")
        last = prepared["last_name"].fillna("")
        prepared["contact_name"] = (first + " " + last).str.strip()
        prepared["as_of_date"] = as_of_str
        prepared["_prio_rank"] = (
            prepared["priority"].map(PRIORITY_SORT_ORDER).fillna(99)
        )
        prepared = prepared.sort_values(
            by=["_prio_rank", "lead_score", "lead_id"],
            ascending=[True, False, True],
        )

    counts: Dict[str, int] = {}
    for team in TEAMS:
        filename = TEAM_QUEUE_FILENAMES[team]
        out_path = queues_dir / filename
        if prepared.empty:
            team_df = pd.DataFrame(columns=QUEUE_COLUMNS)
        else:
            team_df = prepared[prepared["team_owner"] == team][QUEUE_COLUMNS]
        team_df.to_csv(out_path, index=False)
        counts[team] = len(team_df)

    return counts


def export_rejects_csv(
    rejected_df: pd.DataFrame,
    rejects_path: Path,
    as_of_date: date,
) -> int:
    """Export quarantined invalid/duplicate/orphan records to rejects CSV."""
    rejects_path.parent.mkdir(parents=True, exist_ok=True)
    cols = [
        "as_of_date",
        "source_table",
        "record_id",
        "lead_id",
        "rejection_reason",
        "raw_payload",
    ]
    if rejected_df.empty:
        out_df = pd.DataFrame(columns=cols)
    else:
        out_df = rejected_df.copy()
        out_df["as_of_date"] = as_of_date.isoformat()
        out_df = out_df[cols]
    out_df.to_csv(rejects_path, index=False)
    return len(out_df)
