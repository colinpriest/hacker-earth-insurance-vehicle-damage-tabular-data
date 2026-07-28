"""Stage D: validate, merge and release.

Joins the canonical claims table to the validated image features, assigns a final
`inclusion_status` to every claim, and writes the broad and strict release
tables together with an exclusion log, a validation report and the
machine-readable schema.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pandas as pd

from . import config, schema
from .validation import is_review_worthy, validate_extraction, validate_source


def _combine_codes(*series: pd.Series) -> pd.Series:
    """Merge several semicolon-separated code columns into one, de-duplicated."""
    frame = pd.concat(series, axis=1).astype("string")

    def merge(row) -> object:
        codes: set[str] = set()
        for value in row:
            if isinstance(value, str) and value:
                codes.update(part for part in value.split(";") if part)
        return ";".join(sorted(codes)) if codes else pd.NA

    return frame.apply(merge, axis=1).astype("string")


def run() -> pd.DataFrame:
    config.ensure_output_dirs()

    claims = pd.read_parquet(config.CANONICAL_CLAIMS)
    source_checks = validate_source(claims)
    claims = pd.concat([claims, source_checks], axis=1)

    if config.IMAGE_FEATURES.exists():
        features = pd.read_parquet(config.IMAGE_FEATURES)
    else:
        features = pd.DataFrame(columns=["claim_id"])

    if not features.empty:
        features = validate_extraction(features)

        # Merge integrity: extraction must be one row per claim, and every
        # extracted row must join to exactly one source claim.
        duplicated = features["claim_id"].duplicated().sum()
        if duplicated:
            raise ValueError(
                f"{duplicated} duplicate claim_id values in image features; "
                "extraction table must be one row per claim"
            )
        unmatched = set(features["claim_id"]) - set(claims["claim_id"])
        if unmatched:
            raise ValueError(
                f"{len(unmatched)} extracted rows do not join to a source claim, "
                f"e.g. {sorted(unmatched)[:5]}"
            )

    merged = claims.merge(features, on="claim_id", how="left", validate="one_to_one")

    has_extraction = merged["json_valid"].notna() & merged["json_valid"].fillna(False).astype(bool)
    merged["json_valid"] = merged["json_valid"].fillna(False).astype(bool)
    merged["enum_coerced"] = merged.get(
        "enum_coerced", pd.Series(False, index=merged.index)
    ).fillna(False).astype(bool)
    merged["needs_manual_review"] = merged.get(
        "needs_manual_review", pd.Series(False, index=merged.index)
    ).fillna(False).astype(bool)
    merged["api_attempt_count"] = (
        merged.get("api_attempt_count", pd.Series(0, index=merged.index))
        .fillna(0)
        .astype("int64")
    )
    if "extraction_valid" not in merged.columns:
        merged["extraction_valid"] = False
    merged["extraction_valid"] = merged["extraction_valid"].fillna(False).astype(bool)

    # ---- review flags ------------------------------------------------------
    # Combined before inclusion_status is assigned, so that "included_flagged"
    # and needs_manual_review can never disagree.
    merged["review_reason"] = _combine_codes(
        merged.get("review_reason", pd.Series(pd.NA, index=merged.index)),
        merged["source_flag_codes"],
    )
    merged["needs_manual_review"] = merged["review_reason"].map(is_review_worthy)

    # ---- inclusion status --------------------------------------------------
    status = pd.Series("included", index=merged.index, dtype="object")
    attempted = merged["image_available"]

    status = status.mask(merged["needs_manual_review"], "included_flagged")
    status = status.mask(
        attempted & ~has_extraction, "excluded_invalid_extraction"
    )
    status = status.mask(
        attempted & has_extraction & ~merged["extraction_valid"],
        "excluded_invalid_extraction",
    )
    status = status.mask(~merged["source_valid"], "excluded_invalid_source")
    status = status.mask(~merged["image_available"], "excluded_missing_image")
    merged["inclusion_status"] = status.astype("string")

    reason = _combine_codes(
        merged["source_reason_codes"],
        merged.get("extraction_fatal_codes", pd.Series(pd.NA, index=merged.index)),
    )
    no_extraction_code = attempted & ~has_extraction
    reason = reason.mask(
        no_extraction_code & reason.isna(), "extraction_missing_or_failed"
    )
    reason = reason.mask(
        ~merged["image_available"] & reason.isna(), "missing_image"
    )
    merged["exclusion_reason"] = reason.where(
        merged["inclusion_status"].str.startswith("excluded"), pd.NA
    ).astype("string")

    # ---- shape the release table ------------------------------------------
    for column in schema.OUTPUT_COLUMN_ORDER:
        if column not in merged.columns:
            merged[column] = pd.NA

    merged["source_condition"] = merged["source_condition"].astype("string")
    for column in ("num_damaged_zones_visible", "num_damaged_zones_derived"):
        merged[column] = pd.to_numeric(merged[column], errors="coerce").astype("Int64")
    for column in ("image_bytes", "image_width", "image_height",
                   "api_input_tokens", "api_output_tokens"):
        merged[column] = pd.to_numeric(merged[column], errors="coerce").astype("Int64")

    broad = merged[schema.OUTPUT_COLUMN_ORDER].copy()
    broad = broad.sort_values("claim_id").reset_index(drop=True)

    included = broad["inclusion_status"].isin(["included", "included_flagged"])
    broad_release = broad[included].reset_index(drop=True)

    # ---- strict release ----------------------------------------------------
    severe_codes = {
        "damage_absent_but_zones_damaged",
        "zero_zones_but_damage_present",
        "severity_none_but_damage_present",
        "damage_absent_but_severity_set",
        "zone_count_mismatch",
        "excess_burned_zones",
        "tow_drivability_contradiction",
        "upright_drivability_contradiction",
    }

    def has_severe(value) -> bool:
        if not isinstance(value, str) or not value:
            return False
        return bool(severe_codes & set(value.split(";")))

    strict_mask = (
        broad_release["json_valid"]
        & broad_release["image_available"]
        & broad_release["overall_image_confidence"].ge(config.CONFIDENCE_ACCEPT)
        & broad_release["vehicle_cost"].notna()
        & broad_release["min_coverage"].notna()
        & broad_release["max_coverage"].notna()
        & broad_release["policy_expiry_date"].notna()
        & ~broad_release["review_reason"].map(has_severe)
    )
    strict_release = broad_release[strict_mask].reset_index(drop=True)

    broad_release.to_parquet(config.FINAL_BROAD, index=False)
    strict_release.to_parquet(config.FINAL_STRICT, index=False)
    broad_release.to_csv(config.FINAL_BROAD.with_suffix(".csv"), index=False)
    strict_release.to_csv(config.FINAL_STRICT.with_suffix(".csv"), index=False)

    # ---- exclusion log -----------------------------------------------------
    excluded = broad[~included][
        ["claim_id", "source_split", "inclusion_status", "exclusion_reason"]
    ].reset_index(drop=True)
    excluded.to_csv(config.EXCLUSIONS_CSV, index=False)

    # ---- schema file -------------------------------------------------------
    schema.write_schema_json(config.FINAL_SCHEMA_JSON)
    payload = json.loads(config.FINAL_SCHEMA_JSON.read_text(encoding="utf-8"))
    models = sorted(broad["extraction_model"].dropna().unique().tolist())
    versions = sorted(broad["extraction_prompt_version"].dropna().unique().tolist())
    payload["prompt_version"] = versions
    payload["extraction_models"] = models
    payload["row_counts"] = {
        "canonical": int(len(broad)),
        "broad_release": int(len(broad_release)),
        "strict_release": int(len(strict_release)),
    }
    config.FINAL_SCHEMA_JSON.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    # ---- validation report -------------------------------------------------
    def code_counts(series: pd.Series) -> dict[str, int]:
        counts: dict[str, int] = {}
        for value in series.dropna():
            for code in str(value).split(";"):
                if code:
                    counts[code] = counts.get(code, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: -kv[1]))

    report = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "canonical_rows": int(len(broad)),
        "broad_release_rows": int(len(broad_release)),
        "strict_release_rows": int(len(strict_release)),
        "excluded_rows": int(len(excluded)),
        "inclusion_status_counts": broad["inclusion_status"]
        .value_counts()
        .to_dict(),
        "split_counts": broad_release["source_split"].value_counts().to_dict(),
        "extraction_disposition_counts": broad["extraction_disposition"]
        .value_counts(dropna=False)
        .astype(int)
        .rename(index=str)
        .to_dict(),
        "confidence_band_counts": broad["confidence_band"]
        .value_counts(dropna=False)
        .astype(int)
        .rename(index=str)
        .to_dict(),
        "review_reason_counts": code_counts(broad["review_reason"]),
        "exclusion_reason_counts": code_counts(broad["exclusion_reason"]),
        "overall_image_confidence": {
            "mean": float(broad["overall_image_confidence"].mean(skipna=True)),
            "median": float(broad["overall_image_confidence"].median(skipna=True)),
            "min": float(broad["overall_image_confidence"].min(skipna=True)),
            "max": float(broad["overall_image_confidence"].max(skipna=True)),
        },
        "image_derived_value_counts": {
            column: broad_release[column]
            .value_counts(dropna=False)
            .astype(int)
            .rename(index=str)
            .to_dict()
            for column in schema.CATEGORICAL_FIELD_NAMES
        },
    }
    config.VALIDATION_REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(
        f"[stage D] canonical {len(broad)} | broad release {len(broad_release)} | "
        f"strict release {len(strict_release)} | excluded {len(excluded)}\n"
        f"[stage D] inclusion status: {report['inclusion_status_counts']}\n"
        f"[stage D] -> {config.FINAL_BROAD}\n"
        f"[stage D] -> {config.FINAL_STRICT}\n"
        f"[stage D] -> {config.VALIDATION_REPORT}"
    )
    return broad_release


if __name__ == "__main__":
    run()
