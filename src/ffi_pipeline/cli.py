"""Command-line entry point for the pipeline.

    python -m ffi_pipeline.cli all                 # A -> B -> C -> D -> calibration
    python -m ffi_pipeline.cli acquire             # Stage A only
    python -m ffi_pipeline.cli canonical           # Stage B only
    python -m ffi_pipeline.cli extract --limit 20  # Stage C on a subset
    python -m ffi_pipeline.cli merge               # Stage D only
    python -m ffi_pipeline.cli calibrate           # calibration sample only
"""

from __future__ import annotations

import argparse

from . import (
    calibration,
    config,
    stage_a_acquire,
    stage_b_canonical,
    stage_c_extract,
    stage_d_merge,
    stage_e_analysis,
)
from .config import ExtractionConfig


def _extraction_config(args: argparse.Namespace) -> ExtractionConfig:
    return ExtractionConfig(
        model=args.model,
        reasoning_effort=args.reasoning_effort,
        image_detail=args.image_detail,
        max_workers=args.max_workers,
        max_attempts=args.max_attempts,
        scope=args.scope,
        limit=args.limit,
        claim_ids=tuple(args.claim_id or ()),
        run_label=args.run_label,
    )


def _add_extraction_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--model", default=config.DEFAULT_MODEL)
    parser.add_argument(
        "--scope", default=config.DEFAULT_EXTRACTION_SCOPE,
        choices=["all", "train", "test"],
    )
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--claim-id", action="append", default=None)
    parser.add_argument("--run-label", default=None)
    parser.add_argument("--max-workers", type=int, default=config.DEFAULT_MAX_WORKERS)
    parser.add_argument("--max-attempts", type=int, default=config.DEFAULT_MAX_ATTEMPTS)
    parser.add_argument(
        "--reasoning-effort", default=config.DEFAULT_REASONING_EFFORT,
        choices=["minimal", "low", "medium", "high"],
    )
    parser.add_argument(
        "--image-detail", default=config.DEFAULT_IMAGE_DETAIL,
        choices=["low", "high", "auto"],
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Report what would be extracted without calling the API",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ffi_pipeline",
        description=(
            "Build a tabular vehicle-claims dataset with OpenAI image-derived "
            "features from the HackerEarth / Kaggle Fast, Furious and Insured data."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("acquire", help="Stage A: hash raw files and write the manifest")
    sub.add_parser("canonical", help="Stage B: build canonical_claims.parquet")

    extract = sub.add_parser("extract", help="Stage C: OpenAI image extraction")
    _add_extraction_args(extract)

    sub.add_parser("merge", help="Stage D: validate, merge and write release tables")
    sub.add_parser(
        "analysis", help="Stage E: write the clean analysis table (no audit columns)"
    )

    calibrate = sub.add_parser("calibrate", help="Emit the calibration review sample")
    calibrate.add_argument(
        "--sample-size", type=int, default=config.CALIBRATION_SAMPLE_SIZE
    )
    calibrate.add_argument("--seed", type=int, default=config.CALIBRATION_RANDOM_SEED)

    run_all = sub.add_parser("all", help="Run every stage in order")
    _add_extraction_args(run_all)
    run_all.add_argument(
        "--skip-calibration", action="store_true",
        help="Do not emit the calibration review sample",
    )

    args = parser.parse_args(argv)

    if args.command == "acquire":
        stage_a_acquire.run()
    elif args.command == "canonical":
        stage_b_canonical.run()
    elif args.command == "extract":
        stage_c_extract.run(_extraction_config(args), dry_run=args.dry_run)
    elif args.command == "merge":
        stage_d_merge.run()
    elif args.command == "analysis":
        stage_e_analysis.run()
    elif args.command == "calibrate":
        calibration.run(args.sample_size, args.seed)
    elif args.command == "all":
        stage_a_acquire.run()
        stage_b_canonical.run()
        stage_c_extract.run(_extraction_config(args), dry_run=args.dry_run)
        stage_d_merge.run()
        stage_e_analysis.run()
        if not args.skip_calibration and not args.dry_run:
            calibration.run()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
