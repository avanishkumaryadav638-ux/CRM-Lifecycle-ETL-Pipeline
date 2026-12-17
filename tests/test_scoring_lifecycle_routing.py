"""Tests for lead scoring, lifecycle classification, and team routing precedence."""

from datetime import date

import pandas as pd

from src.config import ScoringConfig, TEAMS
from src.lifecycle import classify_single_lead
from src.routing import route_single_lead
from src.scoring import score_leads


def test_lead_scoring_weights_and_recency() -> None:
    leads_df = pd.DataFrame([{"lead_id": "L001"}, {"lead_id": "L002"}])
    activities_df = pd.DataFrame(
        [
            # L001: demo_request 5 days ago (30 * 1.5 = 45) + web_visit 20 days ago (5 * 1.2 = 6) => 51.0
            {
                "activity_id": "A1",
                "lead_id": "L001",
                "activity_type": "demo_request",
                "activity_date": "2026-11-11",
            },
            {
                "activity_id": "A2",
                "lead_id": "L001",
                "activity_type": "web_visit",
                "activity_date": "2026-10-27",
            },
            # L002: email_open 120 days ago (3 * 0.3 = 0.9)
            {
                "activity_id": "A3",
                "lead_id": "L002",
                "activity_type": "email_open",
                "activity_date": "2026-07-19",
            },
        ]
    )

    scores = score_leads(leads_df, activities_df, as_of_date=date(2026, 11, 16))
    score_map = scores.set_index("lead_id")["lead_score"].to_dict()
    assert score_map["L001"] == 51.0
    assert score_map["L002"] == 0.9

    # Custom config overrides default weights cleanly without code changes
    custom_cfg = ScoringConfig(
        activity_weights={
            "email_open": 10.0,
            "web_visit": 10.0,
            "form_submit": 10.0,
            "call": 10.0,
            "meeting": 10.0,
            "demo_request": 100.0,
        }
    )
    custom_scores = score_leads(
        leads_df, activities_df, as_of_date=date(2026, 11, 16), config=custom_cfg
    )
    custom_map = custom_scores.set_index("lead_id")["lead_score"].to_dict()
    assert custom_map["L001"] == 162.0  # 100*1.5 + 10*1.2


def test_routing_precedence_churned_over_ticket_and_at_risk_over_renewal() -> None:
    # Case 1: Expired contract + open high-severity ticket -> Churned -> Win-back
    churned_row = {
        "order_count": 1,
        "days_to_contract_end": -30,
        "days_since_last_order": 395,
        "latest_contract_end_date": "2026-10-17",
        "latest_order_date": "2025-10-17",
        "total_clv": 60000.0,
        "unresolved_ticket_count": 1,
        "highest_unresolved_severity": "High",
        "has_escalated_ticket": True,
        "open_opp_count": 0,
        "lead_status": "Converted",
        "lead_score": 20.0,
        "activity_count": 3,
        "days_since_last_activity": 20,
        "days_since_created": 400,
        "has_sales_touch": False,
    }
    lc1 = classify_single_lead(churned_row)
    assert lc1["lifecycle_stage"] == "Churned"
    rt1 = route_single_lead({**churned_row, **lc1})
    assert rt1["team_owner"] == "Win-back"
    assert rt1["priority"] == "High"

    # Case 2: Active contract in renewal window + open ticket -> At-Risk -> Service (precedence over Renewals)
    at_risk_renewal_row = {
        **churned_row,
        "days_to_contract_end": 15,
        "latest_contract_end_date": "2026-12-01",
    }
    lc2 = classify_single_lead(at_risk_renewal_row)
    assert lc2["lifecycle_stage"] == "At-Risk"
    rt2 = route_single_lead({**at_risk_renewal_row, **lc2})
    assert rt2["team_owner"] == "Service"
    assert rt2["priority"] == "High"

    # Case 3: Active contract in renewal window, no open ticket -> Renewal Window -> Renewals
    clean_renewal_row = {**at_risk_renewal_row, "unresolved_ticket_count": 0}
    lc3 = classify_single_lead(clean_renewal_row)
    assert lc3["lifecycle_stage"] == "Renewal Window"
    rt3 = route_single_lead({**clean_renewal_row, **lc3})
    assert rt3["team_owner"] == "Renewals"


def test_enterprise_vs_inside_sales_routing() -> None:
    base_sql = {
        "order_count": 0,
        "unresolved_ticket_count": 0,
        "open_opp_count": 1,
        "open_opp_stage": "Negotiation",
        "max_open_opp_amount": 30000.0,
        "company_size": 1200,
        "lead_status": "Qualified",
        "lead_score": 110.0,
        "activity_count": 8,
        "days_since_last_activity": 2,
        "days_since_created": 60,
        "has_sales_touch": True,
        "has_demo_request": True,
        "total_clv": 0.0,
    }
    lc_ent = classify_single_lead(base_sql)
    assert lc_ent["lifecycle_stage"] == "Opportunity"
    rt_ent = route_single_lead({**base_sql, **lc_ent})
    assert rt_ent["team_owner"] == "Enterprise Sales"
    assert rt_ent["team_owner"] in TEAMS

    smb_sql = {**base_sql, "company_size": 80, "max_open_opp_amount": 15000.0}
    rt_smb = route_single_lead({**smb_sql, **lc_ent})
    assert rt_smb["team_owner"] == "Inside Sales"
    assert rt_smb["team_owner"] in TEAMS
