"""Stage E: emit the clean analysis table.

The Stage D release tables carry the full audit trail — provenance, hashes,
confidences, validation flags, sentinel indicators. That is what makes the
pipeline auditable, but it is not what you model on.

This stage projects those tables down to an ordinary analysis table: one row per
claim, and nothing but numeric, date and categorical claim attributes. No
provenance, no hashes, no confidences, no extraction metadata, no boolean
indicator columns, no all-null columns retained for schema stability.

Every column dropped here remains available in
`data/final/claims_with_image_features.parquet`, joinable on `claim_id`.
"""

from __future__ import annotations

import pandas as pd

from . import config, schema

# --------------------------------------------------------------------------- #
# Column selection
# --------------------------------------------------------------------------- #

ID_COLUMN = "claim_id"

# Policy and claim attributes from the original competition data. Renamed to
# drop the `source_` prefix, which described provenance rather than meaning.
SOURCE_RENAMES: dict[str, str] = {
    "source_condition": "condition",
}

NUMERIC_COLUMNS = [
    "vehicle_cost",
    "min_coverage",
    "max_coverage",
    "claim_amount",
    "num_damaged_zones",
]

DATE_COLUMNS = ["policy_expiry_date"]

# `num_damaged_zones` is sourced from num_damaged_zones_derived, the count
# recomputed from the zone columns, so it can never contradict them.
DERIVED_COUNT_SOURCE = "num_damaged_zones_derived"

CATEGORICAL_COLUMNS = [
    "insurance_company",
    "condition",
    "vehicle_type",
    "vehicle_colour",
    "drivable_condition",
    "damage_presence",
    "damage_severity_visible",
    "primary_damage_zone",
    "secondary_damage_zone",
    "damage_pattern",
    *schema.ZONE_FIELDS,
    *schema.PART_FIELDS,
    "airbag_deployed_visible",
    "fluid_leak_visible",
    "vehicle_upright",
    "tow_required_visible_proxy",
    "photo_viewpoint",
    "image_quality",
    "occlusion_level",
    "lighting_condition",
]

# Final column order: identifier, policy terms, target, then image attributes.
COLUMN_ORDER = [
    ID_COLUMN,
    "insurance_company",
    "vehicle_cost",
    "min_coverage",
    "max_coverage",
    "policy_expiry_date",
    "condition",
    "claim_amount",
    "vehicle_type",
    "vehicle_colour",
    "drivable_condition",
    "damage_presence",
    "damage_severity_visible",
    "num_damaged_zones",
    "primary_damage_zone",
    "secondary_damage_zone",
    "damage_pattern",
    *schema.ZONE_FIELDS,
    *schema.PART_FIELDS,
    "airbag_deployed_visible",
    "fluid_leak_visible",
    "vehicle_upright",
    "tow_required_visible_proxy",
    "photo_viewpoint",
    "image_quality",
    "occlusion_level",
    "lighting_condition",
]

# Level sets, used to type each categorical consistently even when a level does
# not happen to occur in a given release.
CATEGORY_LEVELS: dict[str, list[str]] = {
    "insurance_company": schema.INSURANCE_COMPANY_LEVELS,
    "condition": schema.SOURCE_CONDITION_LEVELS,
    **{
        name: list(allowed)
        for name, allowed in schema.EXTRACTED_FIELDS.items()
        if allowed != "int"
    },
}


def build(source: pd.DataFrame) -> pd.DataFrame:
    """Project a Stage D release table down to the analysis table."""
    df = source.rename(columns=SOURCE_RENAMES).copy()
    df["num_damaged_zones"] = df[DERIVED_COUNT_SOURCE]

    missing = [c for c in COLUMN_ORDER if c not in df.columns]
    if missing:
        raise KeyError(f"Release table is missing expected columns: {missing}")

    out = df[COLUMN_ORDER].copy()

    for column in NUMERIC_COLUMNS:
        if column == "num_damaged_zones":
            out[column] = pd.to_numeric(out[column], errors="coerce").astype("Int64")
        else:
            out[column] = pd.to_numeric(out[column], errors="coerce").astype("float64")

    for column in DATE_COLUMNS:
        out[column] = pd.to_datetime(out[column], errors="coerce").dt.date

    for column in CATEGORICAL_COLUMNS:
        levels = CATEGORY_LEVELS[column]
        values = out[column].astype("string")
        unexpected = set(values.dropna().unique()) - set(levels)
        if unexpected:
            raise ValueError(
                f"{column}: values outside the declared level set: {sorted(unexpected)}"
            )
        out[column] = pd.Categorical(values, categories=levels)

    return out.sort_values(ID_COLUMN).reset_index(drop=True)


def _write(df: pd.DataFrame, stem: str) -> None:
    df.to_parquet(config.FINAL_DIR / f"{stem}.parquet", index=False)
    df.to_csv(config.FINAL_DIR / f"{stem}.csv", index=False)


def run() -> pd.DataFrame:
    config.ensure_output_dirs()

    broad = build(pd.read_parquet(config.FINAL_BROAD))
    strict = build(pd.read_parquet(config.FINAL_STRICT))

    _write(broad, "insurance_motor_claims")
    _write(strict, "insurance_motor_claims_strict")

    n_num = len(NUMERIC_COLUMNS)
    n_cat = len(CATEGORICAL_COLUMNS)
    print(
        f"[stage E] analysis table: {len(broad)} rows x {len(broad.columns)} columns "
        f"(1 id, {n_num} numeric, {len(DATE_COLUMNS)} date, {n_cat} categorical)\n"
        f"[stage E] strict variant: {len(strict)} rows\n"
        f"[stage E] -> {config.FINAL_DIR / 'insurance_motor_claims.csv'}\n"
        f"[stage E] -> {config.FINAL_DIR / 'insurance_motor_claims_strict.csv'}"
    )
    return broad


if __name__ == "__main__":
    run()
