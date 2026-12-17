"""CLI entry point orchestrating the CRM Lifecycle ETL Pipeline."""

import argparse
import logging
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Optional

from src.clean import clean_all
from src.config import (
    DEFAULT_AS_OF_DATE,
    DEFAULT_DB_PATH,
    DEFAULT_LIFECYCLE_CONFIG,
    DEFAULT_LOG_DIR,
    DEFAULT_OUTPUT_DIR,
    DEFAULT_QUEUES_DIR,
    DEFAULT_RAW_DIR,
    DEFAULT_SCORING_CONFIG,
    LifecycleConfig,
    ScoringConfig,
)
from src.extract import extract_all
from src.lifecycle import classify_lifecycle
from src.load import export_rejects_csv, export_team_queues, load_warehouse
from src.routing import route_leads
from src.scoring import score_leads


def _configure_logging(log_dir: Path) -> logging.Logger:
    """Configure file + console logging for ETL auditability."""
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "etl_pipeline.log"

    logger = logging.getLogger("crm_lifecycle_etl")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    return logger


def parse_as_of_date(value: str) -> date:
    """Parse --as-of YYYY-MM-DD CLI argument."""
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Invalid --as-of date '{value}'. Expected YYYY-MM-DD."
        ) from exc


def run_pipeline(
    as_of_date: date,
    raw_dir: Path = DEFAULT_RAW_DIR,
    db_path: Path = DEFAULT_DB_PATH,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    queues_dir: Optional[Path] = None,
    log_dir: Path = DEFAULT_LOG_DIR,
    scoring_config: ScoringConfig = DEFAULT_SCORING_CONFIG,
    lifecycle_config: LifecycleConfig = DEFAULT_LIFECYCLE_CONFIG,
) -> Dict[str, Any]:
    """Execute the full Extract -> Clean -> Score -> Classify -> Route -> Load ETL."""
    start_ts = time.perf_counter()
    resolved_queues_dir = queues_dir or output_dir
    rejects_path = output_dir / "rejects.csv"

    logger = _configure_logging(log_dir)
    logger.info("Starting CRM Lifecycle ETL pipeline (as_of_date=%s)", as_of_date)

    raw_data = extract_all(raw_dir)
    logger.info(
        "Extracted raw rows: leads=%d, activities=%d, opportunities=%d, orders=%d, tickets=%d",
        len(raw_data.leads),
        len(raw_data.activities),
        len(raw_data.opportunities),
        len(raw_data.orders),
        len(raw_data.tickets),
    )

    clean_data = clean_all(raw_data, as_of_date)
    logger.info("Cleaning stats: %s", clean_data.cleaning_stats)

    scores_df = score_leads(
        clean_data.leads, clean_data.activities, as_of_date, scoring_config
    )
    classified_df = classify_lifecycle(
        clean_data, scores_df, as_of_date, lifecycle_config
    )
    routed_df = route_leads(classified_df, lifecycle_config)

    duration_ms = int((time.perf_counter() - start_ts) * 1000)
    load_warehouse(
        db_path=db_path,
        clean_data=clean_data,
        routed_df=routed_df,
        as_of_date=as_of_date,
        duration_ms=duration_ms,
        notes=f"Duplicates mapped: {len(clean_data.duplicate_lead_map)}",
    )
    queue_counts = export_team_queues(routed_df, resolved_queues_dir, as_of_date)
    reject_count = export_rejects_csv(
        clean_data.rejected_records, rejects_path, as_of_date
    )

    stage_counts = (
        routed_df["lifecycle_stage"].value_counts().to_dict()
        if not routed_df.empty
        else {}
    )
    logger.info("Lifecycle distribution: %s", stage_counts)
    logger.info("Team queue counts: %s", queue_counts)
    logger.info(
        "Pipeline completed in %d ms. Warehouse=%s, Rejects=%d (%s)",
        duration_ms,
        db_path,
        reject_count,
        rejects_path,
    )

    return {
        "as_of_date": as_of_date.isoformat(),
        "cleaning_stats": clean_data.cleaning_stats,
        "stage_counts": stage_counts,
        "queue_counts": queue_counts,
        "rejects_exported": reject_count,
        "db_path": str(db_path),
        "rejects_path": str(rejects_path),
        "queues_dir": str(resolved_queues_dir),
    }


def build_arg_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Run the CRM Lifecycle ETL Pipeline."
    )
    parser.add_argument(
        "--as-of",
        type=parse_as_of_date,
        default=parse_as_of_date(DEFAULT_AS_OF_DATE),
        help=f"As-of reference date in YYYY-MM-DD format (default: {DEFAULT_AS_OF_DATE})",
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=DEFAULT_RAW_DIR,
        help="Directory containing source CRM CSV files.",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="Path to output SQLite warehouse database.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory for output CSVs (team queues and rejects.csv).",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=DEFAULT_LOG_DIR,
        help="Directory for pipeline log files.",
    )
    return parser


def main() -> None:
    """CLI entry point."""
    parser = build_arg_parser()
    args = parser.parse_args()
    run_pipeline(
        as_of_date=args.as_of,
        raw_dir=args.raw_dir,
        db_path=args.db_path,
        output_dir=args.output_dir,
        queues_dir=args.output_dir,
        log_dir=args.log_dir,
    )


if __name__ == "__main__":
    main()
