"""Data cleaning, validation, deduplication, and quarantine module."""

import json
import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Set, Tuple

import pandas as pd

from src.config import (
    ACTIVITY_TYPES,
    COUNTRY_MAP,
    LEAD_STATUS_MAP,
    OPP_STAGE_MAP,
    SUPPORTED_DATE_FORMATS,
    TICKET_SEVERITY_MAP,
    TICKET_STATUS_MAP,
)
from src.extract import RawCRMData

EMAIL_REGEX = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$")


@dataclass
class CleanCRMData:
    """Container for cleaned CRM DataFrames, duplicate mapping, and rejects."""

    leads: pd.DataFrame
    activities: pd.DataFrame
    opportunities: pd.DataFrame
    orders: pd.DataFrame
    tickets: pd.DataFrame
    duplicate_lead_map: Dict[str, str]
    rejected_records: pd.DataFrame
    cleaning_stats: Dict[str, int]


def normalize_email(raw_email: Any) -> Optional[str]:
    """Trim whitespace and lowercase an email address; return None if blank."""
    if raw_email is None:
        return None
    text = str(raw_email).strip().lower()
    return text if text else None


def is_valid_email(email: Optional[str]) -> bool:
    """Validate normalized email format (single @, no spaces, valid domain TLD)."""
    if not email:
        return False
    if ".." in email:
        return False
    return bool(EMAIL_REGEX.match(email))


def normalize_phone(raw_phone: Any) -> Optional[str]:
    """Normalize valid phone numbers to E.164-like format; discard placeholders.

    Placeholder values such as '12345' or strings with fewer than 7 digits
    are converted to None rather than rejecting the lead.
    """
    if raw_phone is None:
        return None
    text = str(raw_phone).strip()
    if not text:
        return None

    has_plus = text.startswith("+")
    digits = re.sub(r"\D", "", text)

    # Reject short placeholders (e.g. '12345') or single repeated digit strings
    if len(digits) < 7 or len(set(digits)) == 1:
        return None

    if has_plus:
        return f"+{digits}"
    if len(digits) == 10:
        # 10-digit local format like (885) 555-6147 -> +18855556147
        return f"+1{digits}"
    return f"+{digits}"


def parse_mixed_date(raw_date: Any) -> Optional[date]:
    """Parse supported mixed date formats into a datetime.date object."""
    if raw_date is None:
        return None
    text = str(raw_date).strip()
    if not text:
        return None
    for fmt in SUPPORTED_DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_amount(raw_amount: Any) -> Optional[float]:
    """Parse currency strings such as '$60,000' into positive floats."""
    if raw_amount is None:
        return None
    text = str(raw_amount).strip()
    if not text:
        return None
    cleaned = text.replace("$", "").replace(",", "").strip()
    try:
        value = float(cleaned)
    except ValueError:
        return None
    if math.isnan(value) or math.isinf(value) or value <= 0:
        return None
    return round(value, 2)


def normalize_country(raw_country: Any) -> Optional[str]:
    """Standardize country names and abbreviations (e.g., IN/india -> India)."""
    if raw_country is None:
        return None
    text = str(raw_country).strip()
    if not text:
        return None
    return COUNTRY_MAP.get(text.lower(), text.title())


def normalize_mapped_value(
    raw_value: Any, mapping: Dict[str, str]
) -> Optional[str]:
    """Normalize a categorical string using a canonical lookup mapping."""
    if raw_value is None:
        return None
    text = str(raw_value).strip().lower()
    if not text:
        return None
    return mapping.get(text)


def _clean_optional_text(value: Any) -> Optional[str]:
    """Return stripped text or None if empty."""
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _parse_company_size(value: Any) -> Optional[int]:
    """Parse positive integer company_size; return None if blank or invalid."""
    text = _clean_optional_text(value)
    if not text:
        return None
    try:
        num = int(float(text))
        return num if num > 0 else None
    except ValueError:
        return None


def _make_reject(
    source_table: str,
    record_id: str,
    lead_id: Optional[str],
    reason: str,
    row: Dict[str, Any],
) -> Dict[str, Any]:
    """Build a standardized quarantine entry for rejected_records."""
    return {
        "source_table": source_table,
        "record_id": str(record_id),
        "lead_id": str(lead_id) if lead_id is not None and str(lead_id).strip() else None,
        "rejection_reason": reason,
        "raw_payload": json.dumps(row, ensure_ascii=False),
    }


def _lead_completeness_score(row: Dict[str, Any]) -> int:
    """Count populated optional fields to break ties during deduplication."""
    fields = ("phone", "company", "company_size", "industry", "country", "owner")
    return sum(1 for f in fields if row.get(f) is not None)


def clean_leads(
    raw_leads: pd.DataFrame, as_of_date: date
) -> Tuple[pd.DataFrame, Dict[str, str], Set[str], List[Dict[str, Any]], int]:
    """Clean, validate, and deduplicate leads.

    Returns:
        clean_df: Deduplicated clean leads DataFrame.
        duplicate_map: Mapping {duplicate_lead_id: canonical_lead_id}.
        rejected_lead_ids: Set of lead_ids quarantined before deduplication.
        rejects: List of reject dictionaries.
        placeholders_cleared: Count of placeholder/invalid phones set to None.
    """
    rejects: List[Dict[str, Any]] = []
    rejected_lead_ids: Set[str] = set()
    valid_candidates: List[Dict[str, Any]] = []
    placeholders_cleared = 0

    for row in raw_leads.to_dict(orient="records"):
        lead_id = _clean_optional_text(row.get("lead_id"))
        if not lead_id:
            rejects.append(_make_reject("leads", "", None, "Missing lead_id", row))
            continue

        email = normalize_email(row.get("email"))
        if not email:
            rejected_lead_ids.add(lead_id)
            rejects.append(
                _make_reject("leads", lead_id, lead_id, "Missing email address", row)
            )
            continue

        if not is_valid_email(email):
            rejected_lead_ids.add(lead_id)
            rejects.append(
                _make_reject(
                    "leads",
                    lead_id,
                    lead_id,
                    f"Invalid email format: {row.get('email')}",
                    row,
                )
            )
            continue

        created_date = parse_mixed_date(row.get("created_date"))
        if created_date is None:
            rejected_lead_ids.add(lead_id)
            rejects.append(
                _make_reject(
                    "leads",
                    lead_id,
                    lead_id,
                    f"Unparseable created_date: {row.get('created_date')}",
                    row,
                )
            )
            continue

        if created_date > as_of_date:
            rejected_lead_ids.add(lead_id)
            rejects.append(
                _make_reject(
                    "leads",
                    lead_id,
                    lead_id,
                    f"Future created_date ({created_date}) > as_of_date ({as_of_date})",
                    row,
                )
            )
            continue

        lead_status = normalize_mapped_value(row.get("lead_status"), LEAD_STATUS_MAP)
        if not lead_status:
            rejected_lead_ids.add(lead_id)
            rejects.append(
                _make_reject(
                    "leads",
                    lead_id,
                    lead_id,
                    f"Invalid lead_status: {row.get('lead_status')}",
                    row,
                )
            )
            continue

        raw_phone = _clean_optional_text(row.get("phone"))
        phone = normalize_phone(raw_phone)
        if raw_phone is not None and phone is None:
            placeholders_cleared += 1

        valid_candidates.append(
            {
                "lead_id": lead_id,
                "first_name": _clean_optional_text(row.get("first_name")),
                "last_name": _clean_optional_text(row.get("last_name")),
                "email": email,
                "phone": phone,
                "company": _clean_optional_text(row.get("company")),
                "company_size": _parse_company_size(row.get("company_size")),
                "industry": _clean_optional_text(row.get("industry")),
                "country": normalize_country(row.get("country")),
                "source": _clean_optional_text(row.get("source")),
                "lead_status": lead_status,
                "created_date": created_date.isoformat(),
                "owner": _clean_optional_text(row.get("owner")),
                "_raw_row": row,
                "_created_obj": created_date,
            }
        )

    # Group by normalized email to resolve duplicates deterministically:
    # earliest created_date wins, then highest completeness, then smallest lead_id.
    by_email: Dict[str, List[Dict[str, Any]]] = {}
    for item in valid_candidates:
        by_email.setdefault(item["email"], []).append(item)

    canonical_rows: List[Dict[str, Any]] = []
    duplicate_map: Dict[str, str] = {}

    for _, group in by_email.items():
        group_sorted = sorted(
            group,
            key=lambda r: (
                r["_created_obj"],
                -_lead_completeness_score(r),
                r["lead_id"],
            ),
        )
        canonical = dict(group_sorted[0])
        canonical_id = canonical["lead_id"]

        for dup in group_sorted[1:]:
            dup_id = dup["lead_id"]
            duplicate_map[dup_id] = canonical_id
            # Enrich missing optional fields on canonical from duplicate if available
            for field_name in (
                "phone",
                "company",
                "company_size",
                "industry",
                "country",
                "owner",
            ):
                if canonical.get(field_name) is None and dup.get(field_name) is not None:
                    canonical[field_name] = dup[field_name]

            rejects.append(
                _make_reject(
                    "leads",
                    dup_id,
                    dup_id,
                    f"Duplicate lead (canonical: {canonical_id})",
                    dup["_raw_row"],
                )
            )

        canonical.pop("_raw_row", None)
        canonical.pop("_created_obj", None)
        canonical_rows.append(canonical)

    canonical_rows.sort(key=lambda r: r["lead_id"])
    clean_df = pd.DataFrame(canonical_rows)
    if clean_df.empty:
        clean_df = pd.DataFrame(columns=raw_leads.columns)

    return clean_df, duplicate_map, rejected_lead_ids, rejects, placeholders_cleared


def _resolve_parent_lead(
    raw_lead_id: Optional[str],
    duplicate_map: Dict[str, str],
    valid_lead_ids: Set[str],
    rejected_lead_ids: Set[str],
) -> Tuple[Optional[str], Optional[str]]:
    """Map duplicate lead_id to canonical lead_id and detect orphans."""
    if not raw_lead_id:
        return None, "Missing lead_id"
    canonical_id = duplicate_map.get(raw_lead_id, raw_lead_id)
    if raw_lead_id in rejected_lead_ids:
        return None, f"Parent lead rejected ({raw_lead_id})"
    if canonical_id not in valid_lead_ids:
        return None, f"Orphan record: lead_id {raw_lead_id} not found in leads"
    return canonical_id, None


def clean_activities(
    raw_activities: pd.DataFrame,
    as_of_date: date,
    duplicate_map: Dict[str, str],
    valid_lead_ids: Set[str],
    rejected_lead_ids: Set[str],
) -> Tuple[pd.DataFrame, List[Dict[str, Any]]]:
    """Clean activities: remap duplicates, check orphans, validate dates & IDs."""
    rejects: List[Dict[str, Any]] = []
    clean_rows: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()

    for row in raw_activities.to_dict(orient="records"):
        activity_id = _clean_optional_text(row.get("activity_id"))
        raw_lead_id = _clean_optional_text(row.get("lead_id"))

        if not activity_id:
            rejects.append(
                _make_reject("activities", "", raw_lead_id, "Missing activity_id", row)
            )
            continue

        if activity_id in seen_ids:
            rejects.append(
                _make_reject(
                    "activities",
                    activity_id,
                    raw_lead_id,
                    f"Duplicate activity_id: {activity_id}",
                    row,
                )
            )
            continue

        canonical_lead_id, parent_err = _resolve_parent_lead(
            raw_lead_id, duplicate_map, valid_lead_ids, rejected_lead_ids
        )
        if parent_err:
            rejects.append(
                _make_reject("activities", activity_id, raw_lead_id, parent_err, row)
            )
            continue

        activity_type = _clean_optional_text(row.get("activity_type"))
        if not activity_type or activity_type.lower() not in ACTIVITY_TYPES:
            rejects.append(
                _make_reject(
                    "activities",
                    activity_id,
                    raw_lead_id,
                    f"Invalid activity_type: {row.get('activity_type')}",
                    row,
                )
            )
            continue

        activity_date = parse_mixed_date(row.get("activity_date"))
        if activity_date is None:
            rejects.append(
                _make_reject(
                    "activities",
                    activity_id,
                    raw_lead_id,
                    f"Unparseable activity_date: {row.get('activity_date')}",
                    row,
                )
            )
            continue

        if activity_date > as_of_date:
            rejects.append(
                _make_reject(
                    "activities",
                    activity_id,
                    raw_lead_id,
                    f"Future activity_date ({activity_date}) > as_of_date ({as_of_date})",
                    row,
                )
            )
            continue

        seen_ids.add(activity_id)
        clean_rows.append(
            {
                "activity_id": activity_id,
                "lead_id": canonical_lead_id,
                "activity_type": activity_type.lower(),
                "activity_date": activity_date.isoformat(),
            }
        )

    columns = ["activity_id", "lead_id", "activity_type", "activity_date"]
    return pd.DataFrame(clean_rows, columns=columns), rejects


def clean_opportunities(
    raw_opps: pd.DataFrame,
    duplicate_map: Dict[str, str],
    valid_lead_ids: Set[str],
    rejected_lead_ids: Set[str],
) -> Tuple[pd.DataFrame, List[Dict[str, Any]]]:
    """Clean opportunities: remap duplicates, check orphans, parse amounts & dates."""
    rejects: List[Dict[str, Any]] = []
    clean_rows: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()

    for row in raw_opps.to_dict(orient="records"):
        opp_id = _clean_optional_text(row.get("opp_id"))
        raw_lead_id = _clean_optional_text(row.get("lead_id"))

        if not opp_id:
            rejects.append(
                _make_reject("opportunities", "", raw_lead_id, "Missing opp_id", row)
            )
            continue

        if opp_id in seen_ids:
            rejects.append(
                _make_reject(
                    "opportunities",
                    opp_id,
                    raw_lead_id,
                    f"Duplicate opp_id: {opp_id}",
                    row,
                )
            )
            continue

        canonical_lead_id, parent_err = _resolve_parent_lead(
            raw_lead_id, duplicate_map, valid_lead_ids, rejected_lead_ids
        )
        if parent_err:
            rejects.append(
                _make_reject("opportunities", opp_id, raw_lead_id, parent_err, row)
            )
            continue

        stage = normalize_mapped_value(row.get("stage"), OPP_STAGE_MAP)
        if not stage:
            rejects.append(
                _make_reject(
                    "opportunities",
                    opp_id,
                    raw_lead_id,
                    f"Invalid opportunity stage: {row.get('stage')}",
                    row,
                )
            )
            continue

        amount = parse_amount(row.get("amount"))
        if amount is None:
            rejects.append(
                _make_reject(
                    "opportunities",
                    opp_id,
                    raw_lead_id,
                    f"Invalid amount: {row.get('amount')}",
                    row,
                )
            )
            continue

        close_date = parse_mixed_date(row.get("close_date"))
        if close_date is None:
            rejects.append(
                _make_reject(
                    "opportunities",
                    opp_id,
                    raw_lead_id,
                    f"Unparseable close_date: {row.get('close_date')}",
                    row,
                )
            )
            continue

        seen_ids.add(opp_id)
        clean_rows.append(
            {
                "opp_id": opp_id,
                "lead_id": canonical_lead_id,
                "stage": stage,
                "amount": amount,
                "close_date": close_date.isoformat(),
            }
        )

    columns = ["opp_id", "lead_id", "stage", "amount", "close_date"]
    return pd.DataFrame(clean_rows, columns=columns), rejects


def clean_orders(
    raw_orders: pd.DataFrame,
    as_of_date: date,
    duplicate_map: Dict[str, str],
    valid_lead_ids: Set[str],
    rejected_lead_ids: Set[str],
) -> Tuple[pd.DataFrame, List[Dict[str, Any]]]:
    """Clean orders: remap duplicates, check orphans, validate amounts and dates."""
    rejects: List[Dict[str, Any]] = []
    clean_rows: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()

    for row in raw_orders.to_dict(orient="records"):
        order_id = _clean_optional_text(row.get("order_id"))
        raw_lead_id = _clean_optional_text(row.get("lead_id"))

        if not order_id:
            rejects.append(
                _make_reject("orders", "", raw_lead_id, "Missing order_id", row)
            )
            continue

        if order_id in seen_ids:
            rejects.append(
                _make_reject(
                    "orders",
                    order_id,
                    raw_lead_id,
                    f"Duplicate order_id: {order_id}",
                    row,
                )
            )
            continue

        canonical_lead_id, parent_err = _resolve_parent_lead(
            raw_lead_id, duplicate_map, valid_lead_ids, rejected_lead_ids
        )
        if parent_err:
            rejects.append(
                _make_reject("orders", order_id, raw_lead_id, parent_err, row)
            )
            continue

        order_date = parse_mixed_date(row.get("order_date"))
        if order_date is None:
            rejects.append(
                _make_reject(
                    "orders",
                    order_id,
                    raw_lead_id,
                    f"Unparseable order_date: {row.get('order_date')}",
                    row,
                )
            )
            continue

        if order_date > as_of_date:
            rejects.append(
                _make_reject(
                    "orders",
                    order_id,
                    raw_lead_id,
                    f"Future order_date ({order_date}) > as_of_date ({as_of_date})",
                    row,
                )
            )
            continue

        contract_end_date = parse_mixed_date(row.get("contract_end_date"))
        if contract_end_date is None:
            rejects.append(
                _make_reject(
                    "orders",
                    order_id,
                    raw_lead_id,
                    f"Unparseable contract_end_date: {row.get('contract_end_date')}",
                    row,
                )
            )
            continue

        if contract_end_date < order_date:
            rejects.append(
                _make_reject(
                    "orders",
                    order_id,
                    raw_lead_id,
                    f"contract_end_date ({contract_end_date}) < order_date ({order_date})",
                    row,
                )
            )
            continue

        amount = parse_amount(row.get("amount"))
        if amount is None:
            rejects.append(
                _make_reject(
                    "orders",
                    order_id,
                    raw_lead_id,
                    f"Invalid amount: {row.get('amount')}",
                    row,
                )
            )
            continue

        seen_ids.add(order_id)
        clean_rows.append(
            {
                "order_id": order_id,
                "lead_id": canonical_lead_id,
                "order_date": order_date.isoformat(),
                "amount": amount,
                "contract_end_date": contract_end_date.isoformat(),
            }
        )

    columns = ["order_id", "lead_id", "order_date", "amount", "contract_end_date"]
    return pd.DataFrame(clean_rows, columns=columns), rejects


def clean_tickets(
    raw_tickets: pd.DataFrame,
    as_of_date: date,
    duplicate_map: Dict[str, str],
    valid_lead_ids: Set[str],
    rejected_lead_ids: Set[str],
) -> Tuple[pd.DataFrame, List[Dict[str, Any]]]:
    """Clean support tickets: remap duplicates, check orphans, validate enums & dates."""
    rejects: List[Dict[str, Any]] = []
    clean_rows: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()

    for row in raw_tickets.to_dict(orient="records"):
        ticket_id = _clean_optional_text(row.get("ticket_id"))
        raw_lead_id = _clean_optional_text(row.get("lead_id"))

        if not ticket_id:
            rejects.append(
                _make_reject("tickets", "", raw_lead_id, "Missing ticket_id", row)
            )
            continue

        if ticket_id in seen_ids:
            rejects.append(
                _make_reject(
                    "tickets",
                    ticket_id,
                    raw_lead_id,
                    f"Duplicate ticket_id: {ticket_id}",
                    row,
                )
            )
            continue

        canonical_lead_id, parent_err = _resolve_parent_lead(
            raw_lead_id, duplicate_map, valid_lead_ids, rejected_lead_ids
        )
        if parent_err:
            rejects.append(
                _make_reject("tickets", ticket_id, raw_lead_id, parent_err, row)
            )
            continue

        opened_date = parse_mixed_date(row.get("opened_date"))
        if opened_date is None:
            rejects.append(
                _make_reject(
                    "tickets",
                    ticket_id,
                    raw_lead_id,
                    f"Unparseable opened_date: {row.get('opened_date')}",
                    row,
                )
            )
            continue

        if opened_date > as_of_date:
            rejects.append(
                _make_reject(
                    "tickets",
                    ticket_id,
                    raw_lead_id,
                    f"Future opened_date ({opened_date}) > as_of_date ({as_of_date})",
                    row,
                )
            )
            continue

        status = normalize_mapped_value(row.get("status"), TICKET_STATUS_MAP)
        if not status:
            rejects.append(
                _make_reject(
                    "tickets",
                    ticket_id,
                    raw_lead_id,
                    f"Invalid ticket status: {row.get('status')}",
                    row,
                )
            )
            continue

        severity = normalize_mapped_value(row.get("severity"), TICKET_SEVERITY_MAP)
        if not severity:
            rejects.append(
                _make_reject(
                    "tickets",
                    ticket_id,
                    raw_lead_id,
                    f"Invalid ticket severity: {row.get('severity')}",
                    row,
                )
            )
            continue

        seen_ids.add(ticket_id)
        clean_rows.append(
            {
                "ticket_id": ticket_id,
                "lead_id": canonical_lead_id,
                "opened_date": opened_date.isoformat(),
                "status": status,
                "severity": severity,
            }
        )

    columns = ["ticket_id", "lead_id", "opened_date", "status", "severity"]
    return pd.DataFrame(clean_rows, columns=columns), rejects


def clean_all(raw_data: RawCRMData, as_of_date: date) -> CleanCRMData:
    """Run full cleaning, deduplication, remapping, and quarantine across all tables."""
    (
        leads_df,
        duplicate_map,
        rejected_lead_ids,
        lead_rejects,
        placeholders_cleared,
    ) = clean_leads(raw_data.leads, as_of_date)

    valid_lead_ids: Set[str] = (
        set(leads_df["lead_id"].tolist()) if not leads_df.empty else set()
    )

    activities_df, activity_rejects = clean_activities(
        raw_data.activities, as_of_date, duplicate_map, valid_lead_ids, rejected_lead_ids
    )
    opportunities_df, opp_rejects = clean_opportunities(
        raw_data.opportunities, duplicate_map, valid_lead_ids, rejected_lead_ids
    )
    orders_df, order_rejects = clean_orders(
        raw_data.orders, as_of_date, duplicate_map, valid_lead_ids, rejected_lead_ids
    )
    tickets_df, ticket_rejects = clean_tickets(
        raw_data.tickets, as_of_date, duplicate_map, valid_lead_ids, rejected_lead_ids
    )

    all_rejects = (
        lead_rejects + activity_rejects + opp_rejects + order_rejects + ticket_rejects
    )
    reject_columns = [
        "source_table",
        "record_id",
        "lead_id",
        "rejection_reason",
        "raw_payload",
    ]
    rejected_df = pd.DataFrame(all_rejects, columns=reject_columns)

    stats = {
        "raw_leads": len(raw_data.leads),
        "clean_leads": len(leads_df),
        "rejected_leads": len(lead_rejects),
        "duplicate_leads_mapped": len(duplicate_map),
        "placeholder_phones_cleared": placeholders_cleared,
        "raw_activities": len(raw_data.activities),
        "clean_activities": len(activities_df),
        "rejected_activities": len(activity_rejects),
        "raw_opportunities": len(raw_data.opportunities),
        "clean_opportunities": len(opportunities_df),
        "rejected_opportunities": len(opp_rejects),
        "raw_orders": len(raw_data.orders),
        "clean_orders": len(orders_df),
        "rejected_orders": len(order_rejects),
        "raw_tickets": len(raw_data.tickets),
        "clean_tickets": len(tickets_df),
        "rejected_tickets": len(ticket_rejects),
        "total_rejected": len(rejected_df),
    }

    return CleanCRMData(
        leads=leads_df,
        activities=activities_df,
        opportunities=opportunities_df,
        orders=orders_df,
        tickets=tickets_df,
        duplicate_lead_map=duplicate_map,
        rejected_records=rejected_df,
        cleaning_stats=stats,
    )
