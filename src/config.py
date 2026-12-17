"""Central configuration for the CRM Lifecycle ETL Pipeline.

Keeping all scoring weights, recency multipliers, lifecycle thresholds,
normalization mappings, and team definitions in one module avoids hardcoding
magic numbers across the codebase and makes tuning straightforward.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RAW_DIR = PROJECT_ROOT / "data" / "raw"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"
DEFAULT_QUEUES_DIR = DEFAULT_OUTPUT_DIR
DEFAULT_DB_PATH = DEFAULT_OUTPUT_DIR / "crm_warehouse.db"
DEFAULT_LOG_DIR = PROJECT_ROOT / "logs"

DEFAULT_AS_OF_DATE = "2026-11-16"

# Canonical list of the 9 target teams (exact required names)
TEAMS: List[str] = [
    "Inside Sales",
    "Enterprise Sales",
    "Customer Success (Onboarding)",
    "Service",
    "Renewals",
    "Win-back",
    "Account Management",
    "Marketing Nurture",
    "Reactivation",
]

TEAM_QUEUE_FILENAMES: Dict[str, str] = {
    "Inside Sales": "inside_sales.csv",
    "Enterprise Sales": "enterprise_sales.csv",
    "Customer Success (Onboarding)": "onboarding.csv",
    "Service": "service.csv",
    "Renewals": "renewals.csv",
    "Win-back": "win_back.csv",
    "Account Management": "account_management.csv",
    "Marketing Nurture": "marketing_nurture.csv",
    "Reactivation": "reactivation.csv",
}

# Normalization mappings
COUNTRY_MAP: Dict[str, str] = {
    "india": "India",
    "in": "India",
    "usa": "USA",
    "us": "USA",
    "united states": "USA",
    "uk": "UK",
    "united kingdom": "UK",
    "germany": "Germany",
    "uae": "UAE",
}

LEAD_STATUS_MAP: Dict[str, str] = {
    "new": "New",
    "working": "Working",
    "qualified": "Qualified",
    "converted": "Converted",
    "lost": "Lost",
    "disqualified": "Disqualified",
}

OPP_STAGE_MAP: Dict[str, str] = {
    "qualification": "Qualification",
    "proposal": "Proposal",
    "negotiation": "Negotiation",
    "closed won": "Closed Won",
    "closed lost": "Closed Lost",
}

TICKET_STATUS_MAP: Dict[str, str] = {
    "open": "Open",
    "pending": "Pending",
    "escalated": "Escalated",
    "closed": "Closed",
}

TICKET_SEVERITY_MAP: Dict[str, str] = {
    "low": "Low",
    "medium": "Medium",
    "high": "High",
}

ACTIVITY_TYPES = {
    "email_open",
    "web_visit",
    "form_submit",
    "call",
    "meeting",
    "demo_request",
}

OPEN_OPP_STAGES = {"Qualification", "Proposal", "Negotiation"}
UNRESOLVED_TICKET_STATUSES = {"Open", "Pending", "Escalated"}

# Date formats observed and supported in source CRM exports
SUPPORTED_DATE_FORMATS: Tuple[str, ...] = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d-%b-%Y",
)


@dataclass(frozen=True)
class ScoringConfig:
    """Configurable weights and recency multipliers for activity-based scoring."""

    activity_weights: Dict[str, float] = field(
        default_factory=lambda: {
            "email_open": 3.0,
            "web_visit": 5.0,
            "form_submit": 12.0,
            "call": 15.0,
            "meeting": 20.0,
            "demo_request": 30.0,
        }
    )
    # Ordered list of (max_days_since_activity_inclusive, multiplier)
    recency_multipliers: Tuple[Tuple[int, float], ...] = (
        (14, 1.5),
        (30, 1.2),
        (60, 1.0),
        (90, 0.6),
    )
    default_old_multiplier: float = 0.3


@dataclass(frozen=True)
class LifecycleConfig:
    """Configurable thresholds for lifecycle classification and team routing."""

    mql_score_threshold: float = 40.0
    hot_mql_score_threshold: float = 70.0
    onboarding_window_days: int = 30
    renewal_window_days: int = 60
    dormant_inactivity_days: int = 90
    dormant_new_lead_no_activity_days: int = 60
    enterprise_min_company_size: int = 500
    enterprise_min_opp_amount: float = 50000.0
    high_value_clv_threshold: float = 50000.0


DEFAULT_SCORING_CONFIG = ScoringConfig()
DEFAULT_LIFECYCLE_CONFIG = LifecycleConfig()
