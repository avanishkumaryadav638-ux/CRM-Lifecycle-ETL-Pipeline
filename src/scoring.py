"""Configurable activity-based lead scoring module."""

from datetime import date
from typing import Optional

import pandas as pd

from src.config import DEFAULT_SCORING_CONFIG, ScoringConfig


def get_recency_multiplier(
    days_ago: int, config: ScoringConfig = DEFAULT_SCORING_CONFIG
) -> float:
    """Return recency multiplier based on days elapsed since the activity."""
    if days_ago < 0:
        raise ValueError(f"days_ago cannot be negative, got {days_ago}")
    for max_days, multiplier in config.recency_multipliers:
        if days_ago <= max_days:
            return multiplier
    return config.default_old_multiplier


def score_leads(
    leads_df: pd.DataFrame,
    activities_df: pd.DataFrame,
    as_of_date: date,
    config: ScoringConfig = DEFAULT_SCORING_CONFIG,
) -> pd.DataFrame:
    """Compute activity-based lead scores and engagement summaries per clean lead.

    Each valid activity contributes `base_weight * recency_multiplier` toward the
    lead's total score. Leads with zero activities receive a score of 0.0.
    """
    summary_cols = [
        "lead_id",
        "lead_score",
        "activity_count",
        "last_activity_date",
        "days_since_last_activity",
        "has_demo_request",
        "has_sales_touch",
    ]
    if leads_df.empty:
        return pd.DataFrame(columns=summary_cols)

    base_leads = leads_df[["lead_id"]].copy()

    if activities_df.empty:
        base_leads["lead_score"] = 0.0
        base_leads["activity_count"] = 0
        base_leads["last_activity_date"] = None
        base_leads["days_since_last_activity"] = None
        base_leads["has_demo_request"] = False
        base_leads["has_sales_touch"] = False
        return base_leads[summary_cols]

    acts = activities_df.copy()
    acts["_act_date"] = pd.to_datetime(acts["activity_date"]).dt.date
    acts["days_ago"] = acts["_act_date"].apply(lambda d: (as_of_date - d).days)
    acts["base_weight"] = (
        acts["activity_type"].map(config.activity_weights).fillna(0.0)
    )
    acts["recency_multiplier"] = acts["days_ago"].apply(
        lambda days: get_recency_multiplier(days, config)
    )
    acts["weighted_points"] = acts["base_weight"] * acts["recency_multiplier"]
    acts["is_demo"] = acts["activity_type"] == "demo_request"
    acts["is_sales_touch"] = acts["activity_type"].isin(
        {"call", "meeting", "demo_request"}
    )

    agg = (
        acts.groupby("lead_id", as_index=False)
        .agg(
            lead_score=("weighted_points", "sum"),
            activity_count=("activity_id", "count"),
            _last_date=("_act_date", "max"),
            has_demo_request=("is_demo", "any"),
            has_sales_touch=("is_sales_touch", "any"),
        )
    )
    agg["lead_score"] = agg["lead_score"].round(2)
    agg["last_activity_date"] = agg["_last_date"].apply(lambda d: d.isoformat())
    agg["days_since_last_activity"] = agg["_last_date"].apply(
        lambda d: (as_of_date - d).days
    )
    agg = agg.drop(columns=["_last_date"])

    merged = base_leads.merge(agg, on="lead_id", how="left")
    merged["lead_score"] = merged["lead_score"].fillna(0.0).round(2)
    merged["activity_count"] = merged["activity_count"].fillna(0).astype(int)
    merged["last_activity_date"] = merged["last_activity_date"].where(
        merged["last_activity_date"].notna(), None
    )
    merged["days_since_last_activity"] = merged["days_since_last_activity"].apply(
        lambda v: int(v) if pd.notna(v) else None
    )
    merged["has_demo_request"] = merged["has_demo_request"].eq(True)
    merged["has_sales_touch"] = merged["has_sales_touch"].eq(True)

    return merged[summary_cols]
