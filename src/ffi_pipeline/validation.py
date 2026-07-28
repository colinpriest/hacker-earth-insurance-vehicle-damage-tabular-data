"""Validation rules for the source table, the extraction output and the merge.

Every rule emits a stable reason code. Rows are never silently dropped: they are
given a disposition (`accepted`, `accepted_with_flags`, `reextract`, `excluded`)
and their reason codes are logged.
"""

from __future__ import annotations

import pandas as pd

from . import config, schema


# Codes that record an expected structural property of the data rather than a
# defect. They are kept in `review_reason` for audit, but do not by themselves
# set `needs_manual_review` — otherwise every unlabelled test row would demand
# human attention it does not need.
INFORMATIONAL_CODES = frozenset({"unlabelled_split"})


def is_review_worthy(codes: object) -> bool:
    """Whether a semicolon-separated code string contains a real review trigger."""
    if not isinstance(codes, str) or not codes:
        return False
    present = {code for code in codes.split(";") if code}
    return bool(present - INFORMATIONAL_CODES)


def _join(codes: pd.Series) -> pd.Series:
    """Collapse a series of per-row code lists into semicolon-separated strings."""
    return codes.apply(lambda items: ";".join(sorted(set(items))) if items else pd.NA).astype(
        "string"
    )


# --------------------------------------------------------------------------- #
# Source-table validation
# --------------------------------------------------------------------------- #

def validate_source(claims: pd.DataFrame) -> pd.DataFrame:
    """Apply record-level, duplicate and missingness rules to canonical claims.

    Returns a frame indexed like `claims` with `source_valid`,
    `source_reason_codes` and `source_flag_codes` columns.
    """
    fatal: list[list[str]] = [[] for _ in range(len(claims))]
    flags: list[list[str]] = [[] for _ in range(len(claims))]

    def mark(mask: pd.Series, code: str, is_fatal: bool) -> None:
        target = fatal if is_fatal else flags
        for pos in range(len(claims)):
            if bool(mask.iloc[pos]):
                target[pos].append(code)

    # -- record-level rules (fatal) ----------------------------------------- #
    mark(claims["claim_id"].isna(), "claim_id_null", True)
    mark(claims["duplicate_claim_id"], "claim_id_not_unique", True)

    claim_amount = claims["claim_amount"]
    mark(claim_amount.notna() & claim_amount.lt(0), "claim_amount_negative", True)

    for col in ("min_coverage", "max_coverage", "vehicle_cost"):
        values = claims[col]
        mark(values.notna() & values.lt(0), f"{col}_negative", True)

    both = claims["min_coverage"].notna() & claims["max_coverage"].notna()
    mark(
        both & claims["max_coverage"].lt(claims["min_coverage"]),
        "max_coverage_lt_min_coverage",
        True,
    )

    mark(claims["policy_expiry_date_parse_error"], "policy_expiry_date_unparseable", True)
    mark(claims["claim_amount_conflict"], "claim_amount_conflict", True)

    # -- flags (retained, not excluded) ------------------------------------- #
    mark(~claims["image_available"], "missing_image", False)
    mark(claims["image_read_error"], "image_read_error", False)
    mark(claims["duplicate_image_reuse"], "duplicate_image_reuse", False)
    mark(claims["duplicate_source_row"], "duplicate_source_row", False)
    mark(claims["claim_amount_sentinel"], "claim_amount_sentinel_missing", False)
    mark(claims["missing_financial_fields"], "missing_financial_fields", False)
    # A null claim amount is a genuine gap on the labelled split, but is how the
    # unlabelled hold-out is published, so only the former is flagged.
    mark(
        claims["claim_amount"].isna() & claims["source_split"].eq("train"),
        "missing_claim_amount",
        False,
    )
    mark(claims["source_condition"].isna(), "unlabelled_split", False)

    index = claims.index
    out = pd.DataFrame(index=index)
    out["source_reason_codes"] = _join(pd.Series(fatal, index=index))
    out["source_flag_codes"] = _join(pd.Series(flags, index=index))
    out["source_valid"] = pd.Series([len(f) == 0 for f in fatal], index=index)
    return out


# --------------------------------------------------------------------------- #
# Extraction-output validation
# --------------------------------------------------------------------------- #

def _normalise_enum(value, allowed: list[str]) -> tuple[object, bool]:
    """Coerce a model-supplied value onto an allowed level.

    Returns (value, was_coerced). Unrecoverable values become the level set's
    uncertainty label so that the column never carries an out-of-schema level.
    """
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return pd.NA, False
    text = str(value).strip().lower().replace(" ", "_").replace("-", "_")
    if text in allowed:
        return text, text != str(value)

    aliases = {
        "not_applicable": "unclear",
        "n/a": "unclear",
        "na": "unclear",
        "none_visible": "none",
        "no_damage": "none",
        "grey": "grey",
        "gray": "grey",
        "silver_grey": "silver",
        "true": "yes",
        "false": "no",
        "scratch": "scratched",
        "dent": "dented",
        "burnt": "burned",
        "burn": "burned",
    }
    candidate = aliases.get(text)
    if candidate in allowed:
        return candidate, True

    for fallback in ("unknown", "unclear", "none"):
        if fallback in allowed:
            return fallback, True
    return pd.NA, True


def validate_extraction(features: pd.DataFrame) -> pd.DataFrame:
    """Normalise enums and apply schema, cross-field and confidence rules."""
    if features.empty:
        return features

    df = features.copy()
    index = df.index
    coerced = pd.Series(False, index=index)
    review: list[list[str]] = [[] for _ in range(len(df))]
    fatal: list[list[str]] = [[] for _ in range(len(df))]

    def mark(mask: pd.Series, code: str, is_fatal: bool = False) -> None:
        target = fatal if is_fatal else review
        mask = mask.fillna(False)
        for pos in range(len(df)):
            if bool(mask.iloc[pos]):
                target[pos].append(code)

    # -- enum normalisation -------------------------------------------------- #
    for field, allowed in schema.EXTRACTED_FIELDS.items():
        if allowed == "int" or field not in df.columns:
            continue
        results = df[field].map(lambda v: _normalise_enum(v, allowed))
        df[field] = results.map(lambda pair: pair[0])
        coerced |= results.map(lambda pair: pair[1])

    mark(coerced, "enum_value_coerced")

    # -- schema-level rules -------------------------------------------------- #
    mark(~df["json_valid"].astype(bool), "json_invalid", True)

    zones_count = df["num_damaged_zones_visible"]
    out_of_range = zones_count.notna() & (
        zones_count.lt(schema.NUM_DAMAGED_ZONES_MIN)
        | zones_count.gt(schema.NUM_DAMAGED_ZONES_MAX)
    )
    mark(out_of_range, "num_damaged_zones_out_of_range", True)
    df.loc[out_of_range.fillna(False), "num_damaged_zones_visible"] = pd.NA

    confidence = df["overall_image_confidence"]
    bad_conf = confidence.notna() & (confidence.lt(0) | confidence.gt(1))
    mark(bad_conf, "confidence_out_of_range", True)
    mark(df["json_valid"].astype(bool) & confidence.isna(), "confidence_missing")

    # -- cross-field logic rules --------------------------------------------- #
    zone_cols = [c for c in schema.ZONE_FIELDS if c in df.columns]
    damaged = df[zone_cols].isin(schema.DAMAGED_ZONE_VALUES)
    observed_damaged = damaged.sum(axis=1).astype("Int64")
    df["num_damaged_zones_derived"] = observed_damaged

    mark(
        zones_count.notna() & observed_damaged.ne(zones_count),
        "zone_count_mismatch",
    )

    no_damage = df["damage_presence"].eq("no")
    mark(no_damage & observed_damaged.gt(0), "damage_absent_but_zones_damaged")

    mark(
        zones_count.eq(0) & df["damage_presence"].eq("yes")
        & ~df["image_quality"].eq("poor"),
        "zero_zones_but_damage_present",
    )

    mark(
        df["primary_damage_zone"].eq("unknown") & zones_count.gt(0),
        "primary_zone_unknown_with_damage",
    )

    mark(
        df["damage_severity_visible"].eq("none") & df["damage_presence"].eq("yes"),
        "severity_none_but_damage_present",
    )

    mark(
        df["damage_presence"].eq("no")
        & df["damage_severity_visible"].isin(["minor", "moderate", "severe"]),
        "damage_absent_but_severity_set",
    )

    burned = df[zone_cols].eq("burned").sum(axis=1)
    mark(burned.gt(config.MAX_BURNED_ZONES_BEFORE_REVIEW), "excess_burned_zones")

    mark(
        df["secondary_damage_zone"].isin(schema.ZONE_LABELS)
        & df["secondary_damage_zone"].eq(df["primary_damage_zone"]),
        "secondary_zone_equals_primary",
    )

    # Motorcycles have no doors, hood, trunk, roof or windshield: the spec
    # requires coercion to "unclear" plus a flag.
    motorcycle = df["vehicle_type"].eq("motorcycle")
    if motorcycle.any():
        na_cols = [c for c in schema.MOTORCYCLE_NOT_APPLICABLE_FIELDS if c in df.columns]
        needs_fix = motorcycle & df[na_cols].ne("unclear").any(axis=1)
        for col in na_cols:
            df.loc[motorcycle, col] = "unclear"
        mark(needs_fix, "motorcycle_parts_not_applicable")

    mark(
        df["tow_required_visible_proxy"].eq("no")
        & df["drivable_condition"].eq("clearly_not_drivable"),
        "tow_drivability_contradiction",
    )
    mark(
        df["vehicle_upright"].eq("no") & df["drivable_condition"].eq("clearly_drivable"),
        "upright_drivability_contradiction",
    )

    # -- confidence banding --------------------------------------------------- #
    band = pd.Series(pd.NA, index=index, dtype="string")
    band = band.mask(confidence.ge(config.CONFIDENCE_ACCEPT), "high")
    band = band.mask(
        confidence.ge(config.CONFIDENCE_FLAG) & confidence.lt(config.CONFIDENCE_ACCEPT),
        "moderate",
    )
    band = band.mask(confidence.lt(config.CONFIDENCE_FLAG), "low")
    df["confidence_band"] = band

    mark(band.eq("moderate"), "moderate_confidence")
    mark(band.eq("low"), "low_confidence")

    # -- disposition ---------------------------------------------------------- #
    df["enum_coerced"] = coerced.astype(bool)
    df["review_reason"] = _join(pd.Series(review, index=index))
    df["extraction_fatal_codes"] = _join(pd.Series(fatal, index=index))
    df["needs_manual_review"] = pd.Series(
        [len(items) > 0 for items in review], index=index
    ).astype(bool)
    df["extraction_valid"] = pd.Series(
        [len(items) == 0 for items in fatal], index=index
    ).astype(bool)

    disposition = pd.Series("accepted", index=index, dtype="object")
    disposition = disposition.mask(df["needs_manual_review"], "accepted_with_flags")
    disposition = disposition.mask(band.eq("low"), "reextract")
    disposition = disposition.mask(~df["extraction_valid"], "excluded")
    df["extraction_disposition"] = disposition.astype("string")

    return df
