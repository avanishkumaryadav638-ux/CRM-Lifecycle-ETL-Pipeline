"""Team routing module assigning every clean lead to one of the 9 CRM teams."""

from typing import Any, Dict, List

import pandas as pd

from src.config import DEFAULT_LIFECYCLE_CONFIG, TEAMS, LifecycleConfig


def _is_enterprise(row: Dict[str, Any], config: LifecycleConfig) -> bool:
    """Determine if a lead qualifies for Enterprise Sales vs Inside Sales."""
    raw_size = row.get("company_size")
    company_size = int(raw_size) if raw_size is not None and pd.notna(raw_size) else 0
    opp_amount = float(row.get("max_open_opp_amount") or 0.0)
    return (
        company_size >= config.enterprise_min_company_size
        or opp_amount >= config.enterprise_min_opp_amount
    )


def route_single_lead(
    row: Dict[str, Any],
    config: LifecycleConfig = DEFAULT_LIFECYCLE_CONFIG,
) -> Dict[str, str]:
    """Assign exactly one team, priority, and human-readable routing reason."""
    stage = row["lifecycle_stage"]
    lead_score = float(row.get("lead_score") or 0.0)
    total_clv = float(row.get("total_clv") or 0.0)
    company_size = (
        int(row["company_size"])
        if row.get("company_size") is not None and pd.notna(row.get("company_size"))
        else 0
    )
    opp_amount = float(row.get("max_open_opp_amount") or 0.0)
    days_to_end = (
        int(row["days_to_contract_end"])
        if row.get("days_to_contract_end") is not None
        and pd.notna(row.get("days_to_contract_end"))
        else None
    )
    days_since_order = (
        int(row["days_since_last_order"])
        if row.get("days_since_last_order") is not None
        and pd.notna(row.get("days_since_last_order"))
        else None
    )

    if stage == "Churned":
        team = "Win-back"
        priority = "High" if total_clv >= config.high_value_clv_threshold else "Medium"
        reason = (
            f"Churned customer (contract expired {-days_to_end}d ago, "
            f"historical CLV ${total_clv:,.0f}) -> Win-back outreach"
        )
    elif stage == "At-Risk":
        team = "Service"
        sev = row.get("highest_unresolved_severity") or "Medium"
        is_esc = bool(row.get("has_escalated_ticket"))
        priority = "High" if (sev == "High" or is_esc) else "Medium"
        reason = (
            f"Active customer with {int(row.get('unresolved_ticket_count') or 0)} "
            f"unresolved ticket(s) (highest severity: {sev}) -> Service resolution"
        )
    elif stage == "Renewal Window":
        team = "Renewals"
        priority = (
            "High"
            if (days_to_end is not None and days_to_end <= 30)
            or total_clv >= config.high_value_clv_threshold
            else "Medium"
        )
        reason = (
            f"Subscription ending in {days_to_end} days "
            f"(CLV ${total_clv:,.0f}) -> Renewals follow-up"
        )
    elif stage == "Onboarding":
        team = "Customer Success (Onboarding)"
        priority = (
            "High"
            if total_clv >= config.high_value_clv_threshold
            or (days_since_order is not None and days_since_order <= 14)
            else "Medium"
        )
        reason = (
            f"Recently converted customer (order {days_since_order}d ago, "
            f"CLV ${total_clv:,.0f}) -> Onboarding kickoff"
        )
    elif stage == "Active Customer":
        team = "Account Management"
        priority = "High" if total_clv >= config.high_value_clv_threshold else "Medium"
        reason = (
            f"Healthy active customer (CLV ${total_clv:,.0f}, "
            f"{days_to_end}d until renewal) -> Account expansion & retention"
        )
    elif stage == "Opportunity":
        is_ent = _is_enterprise(row, config)
        team = "Enterprise Sales" if is_ent else "Inside Sales"
        opp_stage = row.get("open_opp_stage")
        priority = (
            "High"
            if opp_stage == "Negotiation"
            or opp_amount >= config.enterprise_min_opp_amount
            or lead_score >= 100
            else "Medium"
        )
        segment = (
            f"enterprise segment (size={company_size}, opp=${opp_amount:,.0f})"
            if is_ent
            else f"SMB/mid-market segment (size={company_size}, opp=${opp_amount:,.0f})"
        )
        reason = f"Active Opportunity ({opp_stage}) in {segment} -> {team}"
    elif stage == "SQL":
        is_ent = _is_enterprise(row, config)
        team = "Enterprise Sales" if is_ent else "Inside Sales"
        priority = (
            "High"
            if lead_score >= 100 or bool(row.get("has_demo_request"))
            else "Medium"
        )
        segment = (
            f"company_size={company_size} (>={config.enterprise_min_company_size})"
            if is_ent
            else f"company_size={company_size} (<{config.enterprise_min_company_size})"
        )
        reason = f"Sales Qualified Lead (score={lead_score:.1f}, {segment}) -> {team}"
    elif stage == "Lost / Disqualified":
        team = "Reactivation"
        priority = (
            "Medium"
            if bool(row.get("has_closed_lost_opp")) and company_size >= 250
            else "Low"
        )
        reason = (
            f"Lead status '{row.get('lead_status')}' with no active contract -> "
            f"Reactivation campaign"
        )
    elif stage == "Dormant":
        team = "Reactivation"
        priority = "Low"
        reason = f"{row.get('classification_reason')} -> Reactivation re-engagement"
    elif stage == "MQL":
        team = "Marketing Nurture"
        priority = "Medium" if lead_score >= config.hot_mql_score_threshold else "Low"
        reason = (
            f"Engaged MQL (score={lead_score:.1f}) awaiting sales qualification -> "
            f"Marketing Nurture"
        )
    else:  # Lead
        team = "Marketing Nurture"
        priority = "Low"
        reason = (
            f"Early-stage lead (score={lead_score:.1f}) -> Marketing Nurture drip"
        )

    if team not in TEAMS:
        raise ValueError(f"Invalid team '{team}' assigned; must be one of {TEAMS}")

    return {
        "team_owner": team,
        "priority": priority,
        "routing_reason": reason,
    }


def route_leads(
    classified_df: pd.DataFrame,
    config: LifecycleConfig = DEFAULT_LIFECYCLE_CONFIG,
) -> pd.DataFrame:
    """Route every clean classified lead to exactly one of the 9 CRM teams."""
    if classified_df.empty:
        out = classified_df.copy()
        out["team_owner"] = pd.Series(dtype="object")
        out["priority"] = pd.Series(dtype="object")
        out["routing_reason"] = pd.Series(dtype="object")
        return out

    routed = classified_df.copy()
    assignments: List[Dict[str, str]] = [
        route_single_lead(row, config) for row in routed.to_dict(orient="records")
    ]
    assign_df = pd.DataFrame(assignments)
    for col in ("team_owner", "priority", "routing_reason"):
        routed[col] = assign_df[col].values

    return routed
