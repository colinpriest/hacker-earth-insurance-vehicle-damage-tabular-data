"""Enumerations, the OpenAI structured-output schema, and the output table schema.

This module is the single source of truth for field names, categorical levels and
types. Stage C constrains the model with the JSON schema built here; Stage D
re-validates every value against the same enums, so that upstream model drift can
never silently widen a categorical level set.
"""

from __future__ import annotations

import json
from typing import Any

# --------------------------------------------------------------------------- #
# Categorical level sets
# --------------------------------------------------------------------------- #

VEHICLE_TYPE = [
    "sedan",
    "hatchback",
    "suv",
    "pickup_ute",
    "van",
    "truck",
    "motorcycle",
    "other",
    "unknown",
]

VEHICLE_COLOUR = [
    "black",
    "white",
    "silver",
    "grey",
    "blue",
    "red",
    "green",
    "yellow",
    "orange",
    "brown",
    "gold",
    "beige",
    "multicolour",
    "unknown",
]

DRIVABLE_CONDITION = [
    "clearly_drivable",
    "possibly_drivable",
    "clearly_not_drivable",
    "unknown",
]

ZONE_DAMAGE = ["none", "scratched", "dented", "burned", "multiple", "unknown"]
DAMAGED_ZONE_VALUES = ("scratched", "dented", "burned", "multiple")

YES_NO_UNCLEAR = ["yes", "no", "unclear"]
AIRBAG_STATE = ["yes", "no", "not_visible", "unclear"]
DAMAGE_SEVERITY_VISIBLE = ["none", "minor", "moderate", "severe", "unclear"]
DAMAGE_PATTERN = ["localized", "multi_panel", "wraparound", "all_over", "unknown"]

ZONE_LABELS = [
    "left",
    "front_left",
    "front",
    "front_right",
    "right",
    "rear_right",
    "rear",
    "rear_left",
    "top",
]
PRIMARY_DAMAGE_ZONE = ZONE_LABELS + ["unknown"]
SECONDARY_DAMAGE_ZONE = ZONE_LABELS + ["none", "unknown"]

PHOTO_VIEWPOINT = [
    "front",
    "front_left",
    "front_right",
    "left",
    "right",
    "rear_left",
    "rear_right",
    "rear",
    "top",
    "mixed",
    "unknown",
]
IMAGE_QUALITY = ["poor", "fair", "good"]
OCCLUSION_LEVEL = ["none", "low", "medium", "high"]
LIGHTING_CONDITION = ["daylight", "night", "indoor", "unclear"]

# Ordinal orderings, exported for downstream modelling and documented in the
# data dictionary. Uncertainty labels are deliberately excluded from the order.
ORDINAL_ORDERS: dict[str, list[str]] = {
    "damage_severity_visible": ["none", "minor", "moderate", "severe"],
    "image_quality": ["poor", "fair", "good"],
    "occlusion_level": ["none", "low", "medium", "high"],
    "drivable_condition": [
        "clearly_not_drivable",
        "possibly_drivable",
        "clearly_drivable",
    ],
}

ZONE_FIELDS = [f"damage_zone_{zone}" for zone in ZONE_LABELS]

PART_FIELDS = [
    "bumper_damage_visible",
    "headlight_damage_visible",
    "windshield_damage_visible",
    "window_damage_visible",
    "wheel_damage_visible",
    "door_damage_visible",
    "hood_damage_visible",
    "trunk_tailgate_damage_visible",
    "roof_damage_visible",
]

# Parts that do not exist on a motorcycle; the specification requires these to be
# coerced to "unclear" and flagged when vehicle_type == "motorcycle".
MOTORCYCLE_NOT_APPLICABLE_FIELDS = [
    "door_damage_visible",
    "hood_damage_visible",
    "trunk_tailgate_damage_visible",
    "roof_damage_visible",
    "windshield_damage_visible",
]

# --------------------------------------------------------------------------- #
# Extracted field catalogue: field name -> allowed values ("int" for the count)
# --------------------------------------------------------------------------- #

EXTRACTED_FIELDS: dict[str, list[str] | str] = {
    "vehicle_type": VEHICLE_TYPE,
    "vehicle_colour": VEHICLE_COLOUR,
    "drivable_condition": DRIVABLE_CONDITION,
    "damage_presence": YES_NO_UNCLEAR,
    "damage_severity_visible": DAMAGE_SEVERITY_VISIBLE,
    "num_damaged_zones_visible": "int",
    "primary_damage_zone": PRIMARY_DAMAGE_ZONE,
    "secondary_damage_zone": SECONDARY_DAMAGE_ZONE,
    "damage_pattern": DAMAGE_PATTERN,
    **{name: ZONE_DAMAGE for name in ZONE_FIELDS},
    **{name: YES_NO_UNCLEAR for name in PART_FIELDS},
    "airbag_deployed_visible": AIRBAG_STATE,
    "fluid_leak_visible": YES_NO_UNCLEAR,
    "vehicle_upright": YES_NO_UNCLEAR,
    "tow_required_visible_proxy": YES_NO_UNCLEAR,
    "photo_viewpoint": PHOTO_VIEWPOINT,
    "image_quality": IMAGE_QUALITY,
    "occlusion_level": OCCLUSION_LEVEL,
    "lighting_condition": LIGHTING_CONDITION,
}

EXTRACTED_FIELD_NAMES = list(EXTRACTED_FIELDS)
CATEGORICAL_FIELD_NAMES = [
    name for name, allowed in EXTRACTED_FIELDS.items() if allowed != "int"
]

NUM_ZONES = len(ZONE_LABELS)
NUM_DAMAGED_ZONES_MIN = 0
NUM_DAMAGED_ZONES_MAX = NUM_ZONES

# Confidence is requested for these fields. The zone fields are covered by a
# single grouped confidence to keep the response compact without losing the
# field-level detail that matters for benchmarking.
CONFIDENCE_FIELDS = [
    "vehicle_type",
    "vehicle_colour",
    "drivable_condition",
    "damage_presence",
    "damage_severity_visible",
    "num_damaged_zones_visible",
    "primary_damage_zone",
    "damage_pattern",
    "damage_zones",
    "parts",
    "airbag_deployed_visible",
    "fluid_leak_visible",
    "vehicle_upright",
    "tow_required_visible_proxy",
    "photo_viewpoint",
]

RESPONSE_SCHEMA_NAME = "vehicle_damage_extraction"


def build_response_schema() -> dict[str, Any]:
    """Build the strict JSON schema sent to the OpenAI Responses API.

    `additionalProperties` is false everywhere and every property is required,
    as required by OpenAI strict structured outputs and by the specification's
    "no additional fields beyond schema" rule.
    """
    observations: dict[str, Any] = {}
    for name, allowed in EXTRACTED_FIELDS.items():
        if allowed == "int":
            observations[name] = {
                "type": "integer",
                "minimum": NUM_DAMAGED_ZONES_MIN,
                "maximum": NUM_DAMAGED_ZONES_MAX,
                "description": (
                    "Count of the nine zones showing visible damage; must equal "
                    "the number of damage_zone_* fields set to scratched, "
                    "dented, burned or multiple."
                ),
            }
        else:
            observations[name] = {"type": "string", "enum": list(allowed)}

    confidences = {
        name: {"type": "number", "minimum": 0.0, "maximum": 1.0}
        for name in CONFIDENCE_FIELDS
    }

    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["observations", "confidences", "overall_image_confidence"],
        "properties": {
            "observations": {
                "type": "object",
                "additionalProperties": False,
                "required": list(observations),
                "properties": observations,
            },
            "confidences": {
                "type": "object",
                "additionalProperties": False,
                "required": list(confidences),
                "properties": confidences,
                "description": (
                    "Per-field confidence in [0,1]. 'damage_zones' covers the nine "
                    "damage_zone_* fields and 'parts' covers the *_damage_visible "
                    "part fields."
                ),
            },
            "overall_image_confidence": {
                "type": "number",
                "minimum": 0.0,
                "maximum": 1.0,
                "description": (
                    "Overall confidence that this extraction faithfully describes "
                    "the photograph."
                ),
            },
        },
    }


# --------------------------------------------------------------------------- #
# Output table schema
# --------------------------------------------------------------------------- #

INCLUSION_STATUSES = [
    "included",
    "included_flagged",
    "excluded_missing_image",
    "excluded_invalid_source",
    "excluded_invalid_extraction",
]

DISPOSITIONS = ["accepted", "accepted_with_flags", "reextract", "excluded"]

SOURCE_SPLITS = ["train", "test"]

INSURANCE_COMPANY_LEVELS = [
    "A",
    "AA",
    "AC",
    "B",
    "BB",
    "BC",
    "BQ",
    "C",
    "DA",
    "O",
    "RE",
]

SOURCE_CONDITION_LEVELS = ["0", "1"]


def _col(name: str, dtype: str, nullable: bool, description: str,
         enum: list[str] | None = None, group: str = "") -> dict[str, Any]:
    entry: dict[str, Any] = {
        "name": name,
        "type": dtype,
        "nullable": nullable,
        "group": group,
        "description": description,
    }
    if enum is not None:
        entry["enum"] = list(enum)
    return entry


def output_table_schema() -> list[dict[str, Any]]:
    """Machine-readable schema for `claims_with_image_features.parquet`."""
    zone_desc = "Most severe visible damage type in the {} zone."
    part_desc = "Whether damage to the {} is visible in the photograph."

    cols: list[dict[str, Any]] = [
        # -- identifier and provenance ------------------------------------- #
        _col("claim_id", "string", False,
             "Unique claim identifier, derived from the image filename stem.",
             group="identifier_provenance"),
        _col("source_dataset", "string", False,
             "Source dataset label.", group="identifier_provenance"),
        _col("source_url", "string", False,
             "Kaggle dataset URL the data were downloaded from.",
             group="identifier_provenance"),
        _col("origin_url", "string", True,
             "HackerEarth competition URL the Kaggle dataset mirrors.",
             group="identifier_provenance"),
        _col("source_download_timestamp_utc", "timestamp[us, UTC]", False,
             "UTC time the raw archive was acquired locally.",
             group="identifier_provenance"),
        _col("source_file_name", "string", True,
             "Original competition file the row came from.",
             enum=["train.csv", "test.csv"], group="identifier_provenance"),
        _col("source_split", "string", False,
             "Competition split the row belongs to.",
             enum=SOURCE_SPLITS, group="identifier_provenance"),
        _col("image_file_name", "string", True,
             "Original image filename as published (the raw Image_path value).",
             group="identifier_provenance"),
        _col("image_path", "string", True,
             "Project-relative path to the local image file.",
             group="identifier_provenance"),
        _col("image_sha256", "string", True,
             "SHA256 of the image file contents.", group="identifier_provenance"),
        _col("image_bytes", "int64", True,
             "Image file size in bytes.", group="identifier_provenance"),
        _col("image_width", "int64", True,
             "Image width in pixels.", group="identifier_provenance"),
        _col("image_height", "int64", True,
             "Image height in pixels.", group="identifier_provenance"),
        _col("image_available", "boolean", False,
             "Whether the image file exists and was readable as an image.",
             group="identifier_provenance"),
        _col("image_read_error", "boolean", False,
             "Whether the image file exists but could not be decoded.",
             group="identifier_provenance"),
        _col("duplicate_image_reuse", "boolean", False,
             "Whether this image hash is attached to more than one claim row.",
             group="identifier_provenance"),
        _col("inclusion_status", "string", False,
             "Final inclusion disposition of the row.",
             enum=INCLUSION_STATUSES, group="identifier_provenance"),
        _col("exclusion_reason", "string", True,
             "Semicolon-separated reason codes when the row is excluded.",
             group="identifier_provenance"),

        # -- original competition tabular fields ---------------------------- #
        _col("insurance_company", "string", True,
             "Anonymised insurer code from the competition data.",
             enum=INSURANCE_COMPANY_LEVELS, group="source_tabular"),
        _col("vehicle_cost", "float64", True,
             "Stated cost of the insured vehicle (Cost_of_vehicle).",
             group="source_tabular"),
        _col("min_coverage", "float64", True,
             "Minimum coverage amount on the policy (Min_coverage).",
             group="source_tabular"),
        _col("max_coverage", "float64", True,
             "Maximum coverage amount on the policy (Max_coverage).",
             group="source_tabular"),
        _col("policy_expiry_date", "date32", True,
             "Policy expiry date (Expiry_date).", group="source_tabular"),
        _col("source_condition", "string", True,
             "Original competition Condition label; '1' indicates the claim was "
             "assessed as damaged. Null for the test split, which is unlabelled.",
             enum=SOURCE_CONDITION_LEVELS, group="source_tabular"),
        _col("source_severity", "string", True,
             "Original competition Severity field. Not present in the released "
             "Kaggle data, so always null; retained for schema stability.",
             group="source_tabular"),
        _col("claim_amount_raw_amount", "float64", True,
             "Raw Amount column exactly as published, including sentinels.",
             group="source_tabular"),
        _col("claim_amount_raw_claim", "float64", True,
             "Raw claim column where present. Not in the released Kaggle data, "
             "so always null; retained for schema stability.",
             group="source_tabular"),
        _col("claim_amount", "float64", True,
             "Canonical claim amount after sentinel harmonisation.",
             group="source_tabular"),
        _col("claim_amount_conflict", "boolean", False,
             "Whether the raw Amount and claim fields disagree materially.",
             group="source_tabular"),
        _col("claim_amount_sentinel", "boolean", False,
             "Whether the raw Amount was a missing-value sentinel (-999).",
             group="source_tabular"),
        _col("source_missing_fields", "string", True,
             "Semicolon-separated list of source columns that were null.",
             group="source_tabular"),

        # -- OpenAI-derived image fields ------------------------------------ #
        _col("vehicle_type", "string", True,
             "Vehicle body type as seen in the photograph.",
             enum=VEHICLE_TYPE, group="image_derived"),
        _col("vehicle_colour", "string", True,
             "Dominant exterior colour of the vehicle.",
             enum=VEHICLE_COLOUR, group="image_derived"),
        _col("drivable_condition", "string", True,
             "Visible-proxy assessment of whether the vehicle could be driven.",
             enum=DRIVABLE_CONDITION, group="image_derived"),
        _col("damage_presence", "string", True,
             "Whether any damage is visible in the photograph.",
             enum=YES_NO_UNCLEAR, group="image_derived"),
        _col("damage_severity_visible", "string", True,
             "Overall visible damage severity (ordinal).",
             enum=DAMAGE_SEVERITY_VISIBLE, group="image_derived"),
        _col("num_damaged_zones_visible", "int64", True,
             "Number of the nine zones showing visible damage (0-9), as reported "
             "by the model.", group="image_derived"),
        _col("num_damaged_zones_derived", "int64", True,
             "Number of damage_zone_* fields set to a damaged value, recomputed "
             "during validation. Always internally consistent with the zone "
             "columns; disagreement with num_damaged_zones_visible raises the "
             "zone_count_mismatch flag.", group="image_derived"),
        _col("primary_damage_zone", "string", True,
             "Worst-damaged zone.", enum=PRIMARY_DAMAGE_ZONE,
             group="image_derived"),
        _col("secondary_damage_zone", "string", True,
             "Second worst-damaged zone.", enum=SECONDARY_DAMAGE_ZONE,
             group="image_derived"),
        _col("damage_pattern", "string", True,
             "Spatial pattern of the visible damage.", enum=DAMAGE_PATTERN,
             group="image_derived"),
    ]

    cols += [
        _col(f"damage_zone_{zone}", "string", True,
             zone_desc.format(zone.replace("_", "-")),
             enum=ZONE_DAMAGE, group="image_derived")
        for zone in ZONE_LABELS
    ]

    part_names = {
        "bumper_damage_visible": "bumper",
        "headlight_damage_visible": "headlights",
        "windshield_damage_visible": "windshield",
        "window_damage_visible": "side or rear windows",
        "wheel_damage_visible": "wheels or tyres",
        "door_damage_visible": "doors",
        "hood_damage_visible": "hood/bonnet",
        "trunk_tailgate_damage_visible": "trunk/boot or tailgate",
        "roof_damage_visible": "roof",
    }
    cols += [
        _col(name, "string", True, part_desc.format(label),
             enum=YES_NO_UNCLEAR, group="image_derived")
        for name, label in part_names.items()
    ]

    cols += [
        _col("airbag_deployed_visible", "string", True,
             "Whether a deployed airbag is visible.", enum=AIRBAG_STATE,
             group="image_derived"),
        _col("fluid_leak_visible", "string", True,
             "Whether leaking or pooled vehicle fluid is visible.",
             enum=YES_NO_UNCLEAR, group="image_derived"),
        _col("vehicle_upright", "string", True,
             "Whether the vehicle rests upright on its wheels.",
             enum=YES_NO_UNCLEAR, group="image_derived"),
        _col("tow_required_visible_proxy", "string", True,
             "Visual proxy for whether the vehicle would need towing.",
             enum=YES_NO_UNCLEAR, group="image_derived"),
        _col("photo_viewpoint", "string", True,
             "Dominant camera viewpoint relative to the vehicle.",
             enum=PHOTO_VIEWPOINT, group="image_derived"),
        _col("image_quality", "string", True,
             "Overall photographic quality (ordinal).", enum=IMAGE_QUALITY,
             group="image_derived"),
        _col("occlusion_level", "string", True,
             "Degree to which the vehicle is occluded (ordinal).",
             enum=OCCLUSION_LEVEL, group="image_derived"),
        _col("lighting_condition", "string", True,
             "Lighting under which the photograph was taken.",
             enum=LIGHTING_CONDITION, group="image_derived"),
    ]

    # -- extraction audit fields -------------------------------------------- #
    cols += [
        _col("extraction_model", "string", True,
             "OpenAI model identifier used for the extraction.",
             group="extraction_audit"),
        _col("extraction_prompt_version", "string", True,
             "Versioned identifier of the extraction prompt.",
             group="extraction_audit"),
        _col("extraction_timestamp_utc", "timestamp[us, UTC]", True,
             "UTC time the extraction response was received.",
             group="extraction_audit"),
        _col("overall_image_confidence", "float64", True,
             "Model's overall confidence in the extraction, in [0,1].",
             group="extraction_audit"),
        _col("confidence_band", "string", True,
             "Banding of overall_image_confidence against the spec thresholds.",
             enum=["high", "moderate", "low"], group="extraction_audit"),
        _col("json_valid", "boolean", False,
             "Whether the raw model response parsed as schema-valid JSON.",
             group="extraction_audit"),
        _col("enum_coerced", "boolean", False,
             "Whether any categorical value had to be normalised to an allowed "
             "level during validation.", group="extraction_audit"),
        _col("needs_manual_review", "boolean", False,
             "Whether any review rule fired for this row.",
             group="extraction_audit"),
        _col("review_reason", "string", True,
             "Semicolon-separated review reason codes.",
             group="extraction_audit"),
        _col("extraction_disposition", "string", True,
             "Disposition assigned by extraction validation.",
             enum=DISPOSITIONS, group="extraction_audit"),
        _col("api_attempt_count", "int64", False,
             "Number of API attempts made for this image.",
             group="extraction_audit"),
        _col("api_error_code", "string", True,
             "Last API error code encountered, if any.",
             group="extraction_audit"),
        _col("api_input_tokens", "int64", True,
             "Input tokens billed for the successful attempt.",
             group="extraction_audit"),
        _col("api_output_tokens", "int64", True,
             "Output tokens billed for the successful attempt.",
             group="extraction_audit"),
    ]

    cols += [
        _col(f"conf_{name}", "float64", True,
             f"Field-level confidence for {name} in [0,1].",
             group="field_confidence")
        for name in CONFIDENCE_FIELDS
    ]

    return cols


OUTPUT_COLUMN_ORDER = [c["name"] for c in output_table_schema()]


def write_schema_json(path) -> None:
    payload = {
        "table": "claims_with_image_features",
        "description": (
            "One row per vehicle insurance claim from the HackerEarth / Kaggle "
            "Fast, Furious and Insured competition, with structured "
            "image-derived fields extracted from the accompanying accident "
            "photograph via the OpenAI API."
        ),
        "primary_key": ["claim_id"],
        "prompt_version": None,
        "columns": output_table_schema(),
        "ordinal_orders": ORDINAL_ORDERS,
        "inclusion_statuses": INCLUSION_STATUSES,
        "dispositions": DISPOSITIONS,
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
