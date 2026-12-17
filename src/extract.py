"""Extraction module for reading raw CRM CSV files safely."""

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List

import pandas as pd

EXPECTED_COLUMNS: Dict[str, List[str]] = {
    "leads": [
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
    ],
    "activities": ["activity_id", "lead_id", "activity_type", "activity_date"],
    "opportunities": ["opp_id", "lead_id", "stage", "amount", "close_date"],
    "orders": ["order_id", "lead_id", "order_date", "amount", "contract_end_date"],
    "tickets": ["ticket_id", "lead_id", "opened_date", "status", "severity"],
}


@dataclass
class RawCRMData:
    """Container for raw DataFrames loaded from source CSVs."""

    leads: pd.DataFrame
    activities: pd.DataFrame
    opportunities: pd.DataFrame
    orders: pd.DataFrame
    tickets: pd.DataFrame


def _read_raw_csv(path: Path, table_name: str) -> pd.DataFrame:
    """Read a CSV as raw strings so validation handles blanks and mixed types."""
    if not path.exists():
        raise FileNotFoundError(f"Missing required input file: {path}")

    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    expected = EXPECTED_COLUMNS[table_name]
    missing_cols = [col for col in expected if col not in df.columns]
    if missing_cols:
        raise ValueError(
            f"Table '{table_name}' in {path} is missing columns: {missing_cols}"
        )
    return df


def extract_all(raw_dir: Path) -> RawCRMData:
    """Extract all five CRM CSV files from raw_dir without modifying them."""
    return RawCRMData(
        leads=_read_raw_csv(raw_dir / "leads.csv", "leads"),
        activities=_read_raw_csv(raw_dir / "activities.csv", "activities"),
        opportunities=_read_raw_csv(raw_dir / "opportunities.csv", "opportunities"),
        orders=_read_raw_csv(raw_dir / "orders.csv", "orders"),
        tickets=_read_raw_csv(raw_dir / "tickets.csv", "tickets"),
    )
