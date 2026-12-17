"""Lifecycle stage classification module with deterministic precedence."""

from datetime import date, datetime
from typing import Any, Dict, List, Optional

import pandas as pd

from src.clean import CleanCRMData
from src.config import (
    DEFAULT_LIFECYCLE_CONFIG,
    OPEN_OPP_STAGES,
    UNRESOLVED_TICKET_STATUSES,
    LifecycleConfig,
)

# Ordered stages where SQL-or-better funnel progression applies
SQL_OR_BETTER_STAGES = {
    "SQL",
    "Opportunity",
    "Onboarding",
    "At-Risk",
    "Renewal Window",
    "Active Customer",
    "Churned",
}

SEVERITY_RANK = {"High": 3, "Medium": 2, "Low": 1}


def _parse_iso(date_str: Optional[str]) -> Optional[date]:
    if not date_str:
        return None
    return datetime.strptime(date_str, "%Y-%m-%d").date()


def _build_lead_signals(
    clean_data: CleanCRMData,
    scores_df: pd.DataFrame,
    as_of_date: date,
) -> pd.DataFrame:
    """Aggregate order, ticket, opportunity, and score signals per clean lead."""
    leads = clean_data.leads.copy()
    if leads.empty:
        return leads

    leads = leads.merge(scores_df, on="lead_id", how="left")
    leads["days_since_created"] = leads["created_date"].apply(
        lambda s: (as_of_date - _parse_iso(s)).days
    )

    # Order aggregates (CLV, latest order date, latest contract end date)
    if not clean_data.orders.empty:
        orders = clean_data.orders.copy()
        orders["_order_d"] = orders["order_date"].apply(_parse_iso)
        orders["_end_d"] = orders["contract_end_date"].apply(_parse_iso)
        orders_sorted = orders.sort_values(["_end_d", "_order_d", "order_id"])
        order_agg = (
            orders_sorted.groupby("lead_id", as_index=False)
            .agg(
                total_clv=("amount", "sum"),
                order_count=("order_id", "count"),
                latest_order_date=("_order_d", "last"),
                latest_contract_end_date=("_end_d", "last"),
            )
        )
        order_agg["total_clv"] = order_agg["total_clv"].round(2)
        order_agg["days_since_last_order"] = order_agg["latest_order_date"].apply(
            lambda d: (as_of_date - d).days
        )
        order_agg["days_to_contract_end"] = order_agg["latest_contract_end_date"].apply(
            lambda d: (d - as_of_date).days
        )
        order_agg["latest_order_date"] = order_agg["latest_order_date"].apply(
            lambda d: d.isoformat()
        )
        order_agg["latest_contract_end_date"] = order_agg[
            "latest_contract_end_date"
        ].apply(lambda d: d.isoformat())
        leads = leads.merge(order_agg, on="lead_id", how="left")
    else:
        leads["total_clv"] = 0.0
        leads["order_count"] = 0
        leads["latest_order_date"] = None
        leads["latest_contract_end_date"] = None
        leads["days_since_last_order"] = None
        leads["days_to_contract_end"] = None

    leads["total_clv"] = leads["total_clv"].fillna(0.0)
    leads["order_count"] = leads["order_count"].fillna(0).astype(int)

    # Open / unresolved ticket aggregates
    if not clean_data.tickets.empty:
        unresolved = clean_data.tickets[
            clean_data.tickets["status"].isin(UNRESOLVED_TICKET_STATUSES)
        ].copy()
        if not unresolved.empty:
            unresolved["_sev_rank"] = unresolved["severity"].map(SEVERITY_RANK).fillna(0)
            unresolved["_is_escalated"] = unresolved["status"] == "Escalated"
            tkt_agg = (
                unresolved.sort_values("_sev_rank")
                .groupby("lead_id", as_index=False)
                .agg(
                    unresolved_ticket_count=("ticket_id", "count"),
                    highest_unresolved_severity=("severity", "last"),
                    has_escalated_ticket=("_is_escalated", "any"),
                )
            )
            leads = leads.merge(tkt_agg, on="lead_id", how="left")
        else:
            leads["unresolved_ticket_count"] = 0
            leads["highest_unresolved_severity"] = None
            leads["has_escalated_ticket"] = False
    else:
        leads["unresolved_ticket_count"] = 0
        leads["highest_unresolved_severity"] = None
        leads["has_escalated_ticket"] = False

    leads["unresolved_ticket_count"] = (
        leads["unresolved_ticket_count"].fillna(0).astype(int)
    )
    leads["highest_unresolved_severity"] = leads["highest_unresolved_severity"].where(
        leads["highest_unresolved_severity"].notna(), None
    )
    leads["has_escalated_ticket"] = leads["has_escalated_ticket"].eq(True)

    # Opportunity aggregates
    if not clean_data.opportunities.empty:
        opps = clean_data.opportunities.copy()
        open_opps = opps[opps["stage"].isin(OPEN_OPP_STAGES)].copy()
        if not open_opps.empty:
            opp_agg = (
                open_opps.sort_values("close_date")
                .groupby("lead_id", as_index=False)
                .agg(
                    open_opp_count=("opp_id", "count"),
                    open_opp_stage=("stage", "last"),
                    max_open_opp_amount=("amount", "max"),
                )
            )
            leads = leads.merge(opp_agg, on="lead_id", how="left")
        else:
            leads["open_opp_count"] = 0
            leads["open_opp_stage"] = None
            leads["max_open_opp_amount"] = 0.0

        closed_lost = opps[opps["stage"] == "Closed Lost"]
        lost_set = set(closed_lost["lead_id"].tolist())
        leads["has_closed_lost_opp"] = leads["lead_id"].isin(lost_set)
    else:
        leads["open_opp_count"] = 0
        leads["open_opp_stage"] = None
        leads["max_open_opp_amount"] = 0.0
        leads["has_closed_lost_opp"] = False

    leads["open_opp_count"] = leads["open_opp_count"].fillna(0).astype(int)
    leads["open_opp_stage"] = leads["open_opp_stage"].where(
        leads["open_opp_stage"].notna(), None
    )
    leads["max_open_opp_amount"] = leads["max_open_opp_amount"].fillna(0.0)

    return leads


def classify_single_lead(
    row: Dict[str, Any],
    config: LifecycleConfig = DEFAULT_LIFECYCLE_CONFIG,
) -> Dict[str, Any]:
    """Classify one lead into exactly one lifecycle stage by strict precedence.

    Precedence order:
      1. Churned          (paid customer with expired contract_end_date < as_of)
      2. At-Risk          (active paid customer with unresolved support ticket)
      3. Renewal Window   (active paid customer with contract ending within 60 days)
      4. Onboarding       (active paid customer with latest order within 30 days)
      5. Active Customer  (steady-state active paid customer)
      6. Opportunity      (non-customer with open Qualification/Proposal/Negotiation opp)
      7. SQL              (non-customer Qualified lead or hot sales-touch lead)
      8. Lost / Disqualified (non-customer marked Lost or Disqualified)
      9. Dormant          (inactive >90d, or New >60d with zero activities)
     10. MQL              (Working lead or score >= mql_score_threshold)
     11. Lead             (early-stage active lead)
    """
    order_count = int(row.get("order_count") or 0)
    days_to_end = row.get("days_to_contract_end")
    days_since_order = row.get("days_since_last_order")
    unresolved_tickets = int(row.get("unresolved_ticket_count") or 0)
    open_opps = int(row.get("open_opp_count") or 0)
    lead_status = row.get("lead_status")
    lead_score = float(row.get("lead_score") or 0.0)
    activity_count = int(row.get("activity_count") or 0)
    days_since_act = row.get("days_since_last_activity")
    days_since_created = int(row.get("days_since_created") or 0)
    has_sales_touch = bool(row.get("has_sales_touch"))

    if order_count > 0 and days_to_end is not None and pd.notna(days_to_end):
        d_end = int(days_to_end)
        d_ord = int(days_since_order) if pd.notna(days_since_order) else 9999
        if d_end < 0:
            stage = "Churned"
            reason = f"Contract expired {-d_end} days ago ({row.get('latest_contract_end_date')})"
        elif unresolved_tickets > 0:
            stage = "At-Risk"
            reason = (
                f"Active customer with {unresolved_tickets} unresolved "
                f"({row.get('highest_unresolved_severity')} severity) ticket(s)"
            )
        elif d_end <= config.renewal_window_days:
            stage = "Renewal Window"
            reason = f"Active contract expires in {d_end} days ({row.get('latest_contract_end_date')})"
        elif d_ord <= config.onboarding_window_days:
            stage = "Onboarding"
            reason = f"New customer order placed {d_ord} days ago ({row.get('latest_order_date')})"
        else:
            stage = "Active Customer"
            reason = (
                f"Healthy active subscription ({d_end} days until renewal, "
                f"no unresolved tickets)"
            )
    elif open_opps > 0 and lead_status not in {"Lost", "Disqualified"}:
        stage = "Opportunity"
        reason = (
            f"Open opportunity in '{row.get('open_opp_stage')}' stage "
            f"(${float(row.get('max_open_opp_amount') or 0):,.0f})"
        )
    elif lead_status == "Qualified" or (
        lead_status not in {"Lost", "Disqualified"}
        and has_sales_touch
        and lead_score >= config.hot_mql_score_threshold
    ):
        stage = "SQL"
        reason = f"Sales qualified (status={lead_status}, lead_score={lead_score:.1f})"
    elif lead_status in {"Lost", "Disqualified"}:
        stage = "Lost / Disqualified"
        reason = f"CRM status is '{lead_status}'"
    elif (
        days_since_act is not None
        and pd.notna(days_since_act)
        and int(days_since_act) > config.dormant_inactivity_days
    ) or (
        activity_count == 0
        and days_since_created > config.dormant_new_lead_no_activity_days
    ):
        stage = "Dormant"
        if activity_count == 0:
            reason = (
                f"Created {days_since_created} days ago with zero logged activities"
            )
        else:
            reason = f"No activity for {int(days_since_act)} days (>{config.dormant_inactivity_days}d)"
    elif lead_status == "Working" or lead_score >= config.mql_score_threshold:
        stage = "MQL"
        reason = f"Marketing qualified (status={lead_status}, lead_score={lead_score:.1f})"
    else:
        stage = "Lead"
        reason = f"Early-stage lead (status={lead_status}, lead_score={lead_score:.1f})"

    return {
        "lifecycle_stage": stage,
        "classification_reason": reason,
        "is_sql_or_better": stage in SQL_OR_BETTER_STAGES,
    }


def classify_lifecycle(
    clean_data: CleanCRMData,
    scores_df: pd.DataFrame,
    as_of_date: date,
    config: LifecycleConfig = DEFAULT_LIFECYCLE_CONFIG,
) -> pd.DataFrame:
    """Classify every clean lead into exactly one lifecycle stage."""
    enriched = _build_lead_signals(clean_data, scores_df, as_of_date)
    if enriched.empty:
        return enriched

    results: List[Dict[str, Any]] = []
    for row in enriched.to_dict(orient="records"):
        res = classify_single_lead(row, config)
        results.append(res)

    res_df = pd.DataFrame(results)
    for col in res_df.columns:
        enriched[col] = res_df[col].values

    return enriched
