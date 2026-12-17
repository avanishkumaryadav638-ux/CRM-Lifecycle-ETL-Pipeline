"""End-to-end integration and idempotency tests for the CRM Lifecycle ETL."""

import sqlite3
from datetime import date
from pathlib import Path

import pandas as pd

from src.config import DEFAULT_RAW_DIR, TEAM_QUEUE_FILENAMES, TEAMS
from src.main import run_pipeline


def test_end_to_end_pipeline_outputs_and_invariants(tmp_path: Path) -> None:
    db_path = tmp_path / "warehouse.db"
    output_dir = tmp_path / "output"
    log_dir = tmp_path / "logs"

    result = run_pipeline(
        as_of_date=date(2026, 11, 16),
        raw_dir=DEFAULT_RAW_DIR,
        db_path=db_path,
        output_dir=output_dir,
        log_dir=log_dir,
    )

    assert db_path.exists()
    assert (output_dir / "rejects.csv").exists()
    assert (log_dir / "etl_pipeline.log").exists()

    # All 9 team CSVs must exist directly in output_dir
    total_queued = 0
    for team in TEAMS:
        q_file = output_dir / TEAM_QUEUE_FILENAMES[team]
        assert q_file.exists(), f"Missing queue file for {team}"
        q_df = pd.read_csv(q_file)
        total_queued += len(q_df)
        if not q_df.empty:
            assert set(q_df["team_owner"].unique()) == {team}

    conn = sqlite3.connect(db_path)
    try:
        clean_leads_count = conn.execute("SELECT COUNT(*) FROM leads;").fetchone()[0]
        lc_count = conn.execute(
            "SELECT COUNT(*) FROM lifecycle_classifications;"
        ).fetchone()[0]
        lc_distinct = conn.execute(
            "SELECT COUNT(DISTINCT lead_id) FROM lifecycle_classifications;"
        ).fetchone()[0]
        ta_count = conn.execute("SELECT COUNT(*) FROM team_assignments;").fetchone()[0]
        ta_distinct = conn.execute(
            "SELECT COUNT(DISTINCT lead_id) FROM team_assignments;"
        ).fetchone()[0]
        teams_used = {
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT team_owner FROM team_assignments;"
            ).fetchall()
        }
        fk_violations = conn.execute("PRAGMA foreign_key_check;").fetchall()
    finally:
        conn.close()

    # Invariant: every clean lead has exactly 1 lifecycle stage and 1 valid team owner
    assert clean_leads_count == result["cleaning_stats"]["clean_leads"]
    assert lc_count == clean_leads_count
    assert lc_distinct == clean_leads_count
    assert ta_count == clean_leads_count
    assert ta_distinct == clean_leads_count
    assert total_queued == clean_leads_count
    assert teams_used.issubset(set(TEAMS))
    assert fk_violations == []


def test_pipeline_is_idempotent_on_rerun(tmp_path: Path) -> None:
    db_path = tmp_path / "warehouse.db"
    output_dir = tmp_path / "output"
    log_dir = tmp_path / "logs"

    run_pipeline(
        as_of_date=date(2026, 11, 16),
        raw_dir=DEFAULT_RAW_DIR,
        db_path=db_path,
        output_dir=output_dir,
        log_dir=log_dir,
    )

    def _snapshot_counts(path: Path) -> dict:
        conn = sqlite3.connect(path)
        try:
            tables = [
                "leads",
                "activities",
                "opportunities",
                "orders",
                "tickets",
                "lifecycle_classifications",
                "team_assignments",
                "rejected_records",
            ]
            return {
                t: conn.execute(f"SELECT COUNT(*) FROM {t};").fetchone()[0]
                for t in tables
            }
        finally:
            conn.close()

    first_counts = _snapshot_counts(db_path)

    # Second run with the same as_of_date must not create duplicates
    run_pipeline(
        as_of_date=date(2026, 11, 16),
        raw_dir=DEFAULT_RAW_DIR,
        db_path=db_path,
        output_dir=output_dir,
        log_dir=log_dir,
    )
    second_counts = _snapshot_counts(db_path)

    assert first_counts == second_counts

    # Audit log should record both runs
    conn = sqlite3.connect(db_path)
    try:
        run_logs_count = conn.execute("SELECT COUNT(*) FROM etl_run_logs;").fetchone()[0]
    finally:
        conn.close()
    assert run_logs_count == 2


def test_empty_team_queues_still_create_all_nine_csvs(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir(parents=True)
    pd.DataFrame(
        [
            {
                "lead_id": "L0001",
                "first_name": "Solo",
                "last_name": "Lead",
                "email": "solo@example.com",
                "phone": "",
                "company": "Solo Co",
                "company_size": "25",
                "industry": "Software",
                "country": "India",
                "source": "Website",
                "lead_status": "New",
                "created_date": "2026-11-10",
                "owner": "",
            }
        ]
    ).to_csv(raw_dir / "leads.csv", index=False)
    pd.DataFrame(
        columns=["activity_id", "lead_id", "activity_type", "activity_date"]
    ).to_csv(raw_dir / "activities.csv", index=False)
    pd.DataFrame(
        columns=["opp_id", "lead_id", "stage", "amount", "close_date"]
    ).to_csv(raw_dir / "opportunities.csv", index=False)
    pd.DataFrame(
        columns=["order_id", "lead_id", "order_date", "amount", "contract_end_date"]
    ).to_csv(raw_dir / "orders.csv", index=False)
    pd.DataFrame(
        columns=["ticket_id", "lead_id", "opened_date", "status", "severity"]
    ).to_csv(raw_dir / "tickets.csv", index=False)

    output_dir = tmp_path / "output"
    run_pipeline(
        as_of_date=date(2026, 11, 16),
        raw_dir=raw_dir,
        db_path=tmp_path / "warehouse.db",
        output_dir=output_dir,
        log_dir=tmp_path / "logs",
    )

    for team in TEAMS:
        q_path = output_dir / TEAM_QUEUE_FILENAMES[team]
        assert q_path.exists()
        df = pd.read_csv(q_path)
        if team == "Marketing Nurture":
            assert len(df) == 1
        else:
            assert len(df) == 0
            assert "lead_id" in df.columns
            assert "routing_reason" in df.columns
