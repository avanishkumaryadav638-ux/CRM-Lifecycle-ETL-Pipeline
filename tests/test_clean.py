"""Tests for data cleaning, deduplication, remapping, and quarantine logic."""

from datetime import date

import pandas as pd

from src.clean import (
    clean_all,
    is_valid_email,
    normalize_country,
    normalize_email,
    normalize_phone,
    parse_amount,
    parse_mixed_date,
)
from src.extract import RawCRMData


def _empty_raw() -> RawCRMData:
    return RawCRMData(
        leads=pd.DataFrame(
            columns=[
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
        ),
        activities=pd.DataFrame(
            columns=["activity_id", "lead_id", "activity_type", "activity_date"]
        ),
        opportunities=pd.DataFrame(
            columns=["opp_id", "lead_id", "stage", "amount", "close_date"]
        ),
        orders=pd.DataFrame(
            columns=["order_id", "lead_id", "order_date", "amount", "contract_end_date"]
        ),
        tickets=pd.DataFrame(
            columns=["ticket_id", "lead_id", "opened_date", "status", "severity"]
        ),
    )


def test_email_cleaning_and_validation() -> None:
    assert normalize_email("  Alice.Smith@Example.COM ") == "alice.smith@example.com"
    assert normalize_email("   ") is None
    assert normalize_email(None) is None

    assert is_valid_email("alice.smith@example.com") is True
    assert is_valid_email("john.doe@@mail.com") is False
    assert is_valid_email("no-at-sign.com") is False
    assert is_valid_email("a@b") is False
    assert is_valid_email("x y@z.com") is False
    assert is_valid_email(None) is False


def test_date_cleaning_mixed_formats() -> None:
    assert parse_mixed_date("2026-11-16") == date(2026, 11, 16)
    assert parse_mixed_date("21/12/2025") == date(2025, 12, 21)
    assert parse_mixed_date("06-Nov-2026") == date(2026, 11, 6)
    assert parse_mixed_date("  30-Mar-2026 ") == date(2026, 3, 30)
    assert parse_mixed_date("not-a-date") is None
    assert parse_mixed_date("") is None


def test_phone_amount_and_country_normalization() -> None:
    assert normalize_phone("+91 9877834855") == "+919877834855"
    assert normalize_phone("(885) 555-6147") == "+18855556147"
    assert normalize_phone("12345") is None
    assert normalize_phone("") is None

    assert parse_amount("$60,000") == 60000.0
    assert parse_amount("5000") == 5000.0
    assert parse_amount("-100") is None
    assert parse_amount("abc") is None

    assert normalize_country("india") == "India"
    assert normalize_country("IN") == "India"
    assert normalize_country("United States") == "USA"
    assert normalize_country("United Kingdom") == "UK"


def test_duplicate_lead_dedup_and_child_remapping() -> None:
    raw = _empty_raw()
    raw.leads = pd.DataFrame(
        [
            {
                "lead_id": "L0001",
                "first_name": "Ada",
                "last_name": "Lovelace",
                "email": "ada@analytical.example.com",
                "phone": "",
                "company": "Analytical Co",
                "company_size": "250",
                "industry": "Software",
                "country": "UK",
                "source": "Website",
                "lead_status": "New",
                "created_date": "2026-09-01",
                "owner": "a.rao",
            },
            {
                "lead_id": "L9001",
                "first_name": "Ada",
                "last_name": "Lovelace",
                "email": "  ADA@ANALYTICAL.EXAMPLE.COM ",
                "phone": "+44 7700900123",
                "company": "Analytical Co",
                "company_size": "250",
                "industry": "Software",
                "country": "UK",
                "source": "Website",
                "lead_status": "New",
                "created_date": "2026-11-12",
                "owner": "a.rao",
            },
        ]
    )
    raw.activities = pd.DataFrame(
        [
            {
                "activity_id": "A001",
                "lead_id": "L9001",
                "activity_type": "web_visit",
                "activity_date": "13-Nov-2026",
            }
        ]
    )
    raw.orders = pd.DataFrame(
        [
            {
                "order_id": "O001",
                "lead_id": "L9001",
                "order_date": "2026-11-10",
                "amount": "$12,000",
                "contract_end_date": "2027-11-10",
            }
        ]
    )

    clean = clean_all(raw, as_of_date=date(2026, 11, 16))
    assert list(clean.leads["lead_id"]) == ["L0001"]
    # Missing phone on canonical L0001 should be enriched from duplicate L9001
    assert clean.leads.loc[0, "phone"] == "+447700900123"
    assert clean.duplicate_lead_map == {"L9001": "L0001"}
    # Child records must be remapped to canonical L0001
    assert list(clean.activities["lead_id"]) == ["L0001"]
    assert list(clean.orders["lead_id"]) == ["L0001"]
    assert clean.orders.loc[0, "amount"] == 12000.0
    # Duplicate lead L9001 must be quarantined, not silently dropped
    assert len(clean.rejected_records) == 1
    assert "Duplicate lead (canonical: L0001)" in clean.rejected_records.loc[0, "rejection_reason"]


def test_orphan_and_future_activity_quarantine() -> None:
    raw = _empty_raw()
    raw.leads = pd.DataFrame(
        [
            {
                "lead_id": "L0001",
                "first_name": "Valid",
                "last_name": "Lead",
                "email": "valid@example.com",
                "phone": "",
                "company": "Valid Co",
                "company_size": "50",
                "industry": "Software",
                "country": "India",
                "source": "Website",
                "lead_status": "New",
                "created_date": "2026-10-01",
                "owner": "",
            },
            {
                "lead_id": "L8000",
                "first_name": "Anon",
                "last_name": "Visitor",
                "email": "",
                "phone": "",
                "company": "",
                "company_size": "",
                "industry": "",
                "country": "",
                "source": "Website",
                "lead_status": "New",
                "created_date": "2026-11-01",
                "owner": "",
            },
        ]
    )
    raw.activities = pd.DataFrame(
        [
            {
                "activity_id": "A001",
                "lead_id": "L7771",
                "activity_type": "web_visit",
                "activity_date": "2026-11-01",
            },
            {
                "activity_id": "A002",
                "lead_id": "L0001",
                "activity_type": "demo_request",
                "activity_date": "2026-12-20",
            },
            {
                "activity_id": "A003",
                "lead_id": "L8000",
                "activity_type": "web_visit",
                "activity_date": "2026-11-05",
            },
        ]
    )
    raw.orders = pd.DataFrame(
        [
            {
                "order_id": "O001",
                "lead_id": "L7771",
                "order_date": "2026-10-01",
                "amount": "5000",
                "contract_end_date": "2027-10-01",
            }
        ]
    )
    raw.tickets = pd.DataFrame(
        [
            {
                "ticket_id": "T001",
                "lead_id": "L7773",
                "opened_date": "2026-11-10",
                "status": "Open",
                "severity": "High",
            }
        ]
    )

    clean = clean_all(raw, as_of_date=date(2026, 11, 16))
    assert len(clean.leads) == 1
    assert len(clean.activities) == 0
    assert len(clean.orders) == 0
    assert len(clean.tickets) == 0
    # 1 rejected lead (L8000) + 3 rejected activities + 1 orphan order + 1 orphan ticket = 6
    assert len(clean.rejected_records) == 6
    reasons = " | ".join(clean.rejected_records["rejection_reason"].tolist())
    assert "Orphan record" in reasons
    assert "Future activity_date" in reasons
    assert "Parent lead rejected" in reasons
    assert "Missing email address" in reasons
