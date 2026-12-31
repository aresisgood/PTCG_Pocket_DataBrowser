"""CLI entrypoint for running the Fail-Closed Dagster Release pipeline."""

from __future__ import annotations

import argparse
import sys

from project_config import BRONZE_DIR, DATA_DIR, DBT_PROJECT_DIR, RELEASE_DIR
from scraper.tournament_dataset import DEFAULT_BACKFILL_DAYS

from .definitions import materialize_release_pipeline
from .resources import (
    CardIngestionConfigResource,
    ModelTrainingConfigResource,
    PipelinePathsResource,
    TournamentIngestionConfigResource,
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the Fail-Closed Dagster asset graph to publish a verified Release bundle."
    )
    parser.add_argument("--data-dir", default=str(DATA_DIR))
    parser.add_argument("--bronze-dir", default=str(BRONZE_DIR))
    parser.add_argument("--staging-dir", default=str(DATA_DIR / "staging"))
    parser.add_argument("--release-dir", default=str(RELEASE_DIR))
    parser.add_argument("--release-version", default=None)
    parser.add_argument("--after", default=None, help="Tournament backfill start YYYY-MM-DD")
    parser.add_argument("--before", default=None, help="Tournament backfill end YYYY-MM-DD")
    parser.add_argument("--lookback-days", type=int, default=DEFAULT_BACKFILL_DAYS)
    parser.add_argument("--max-tournaments", type=int, default=None)
    parser.add_argument("--card-concurrency", type=int, default=4)
    args = parser.parse_args()

    run_result = materialize_release_pipeline(
        paths=PipelinePathsResource(
            data_dir=args.data_dir,
            bronze_dir=args.bronze_dir,
            staging_dir=args.staging_dir,
            release_dir=args.release_dir,
            dbt_project_dir=str(DBT_PROJECT_DIR),
            release_version=args.release_version,
        ),
        card_config=CardIngestionConfigResource(concurrency=args.card_concurrency),
        tournament_config=TournamentIngestionConfigResource(
            after=args.after,
            before=args.before,
            lookback_days=args.lookback_days,
            max_tournaments=args.max_tournaments,
        ),
        model_config=ModelTrainingConfigResource(),
    )
    if not run_result.success:
        print(
            f"Fail-Closed pipeline aborted. Failed steps: {', '.join(run_result.failed_steps)}",
            file=sys.stderr,
        )
        for msg in run_result.error_messages:
            print(msg, file=sys.stderr)
        raise SystemExit(1)

    print(f"Release bundle published -> {run_result.manifest_path}")


if __name__ == "__main__":
    main()
