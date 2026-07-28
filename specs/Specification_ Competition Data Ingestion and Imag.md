<img src="https://r2cdn.perplexity.ai/pplx-full-logo-primary-dark%402x.png" style="height:64px;margin-right:32px"/>

# Specification: Competition Data Ingestion and Image-Derived Structured Feature Extraction

## Purpose

This specification defines a reproducible pipeline for building a single tabular dataset from the HackerEarth / Kaggle **Fast, Furious and Insured** competition data, excluding Fei Huang's synthetic narratives and model outputs, and adding new structured image-derived fields extracted through the OpenAI API. The source competition data consist of vehicle-claim tabular fields and associated accident images; INSURBIAS is a later derivative benchmark that adds synthetic text, prompts, and model predictions, but it also confirms the base claim count and core metadata schema.[^1][^2][^3]

The resulting output is intended for actuarial and synthetic tabular data benchmarking. The design therefore prioritizes deterministic ingestion, schema stability, auditable quality checks, and a clear distinction between original source variables and LLM-derived variables.[^2][^3]

## Provenance and scope

The provenance chain for the intended dataset is: **HackerEarth competition -> Kaggle dataset mirror -> local canonical merged dataset -> OpenAI-derived image labels -> validated analysis table**.[^4][^1][^2]

The specification deliberately excludes all synthetic benchmark additions from INSURBIAS, including GPT-4o claim narratives, counterfactual prompts, and downstream model predictions. INSURBIAS documents that those added files include `narratives.csv`, prompt files, and model prediction CSVs, while the original images are to be downloaded separately from Kaggle.[^2]

The Kaggle/HackerEarth data and the later benchmark both describe the competition data as containing damaged-vehicle images plus claim-related structured fields such as vehicle cost and insurance claim information. The SSRN paper further states that the original base dataset comprises 1,388 vehicle insurance claims with accident photographs and metadata including vehicle cost, minimum and maximum coverage limits, insurance expiry date, and vehicle condition.[^3][^5][^1]

## Deliverables

The pipeline must produce four deliverables:

1. `raw_claims/` local copy of downloaded tabular files and images from Kaggle.
2. `canonical_claims.parquet` one row per claim containing source tabular fields plus image path and provenance metadata.
3. `image_features.parquet` one row per claim containing OpenAI-extracted structured image variables and extraction diagnostics.
4. `claims_with_image_features.parquet` final merged analysis table for actuarial and synthetic-data benchmarking.

A companion machine-readable schema file such as `claims_with_image_features.schema.json` should also be created to lock field names, types, categorical levels, and nullable status.

## Functional requirements

### 1. Downloading competition data

The ingestion pipeline must download the original competition data from the Kaggle mirror of the HackerEarth challenge, not from INSURBIAS.[^1][^4]

Required steps:

1. Authenticate to Kaggle using the Kaggle API.
2. Download the full dataset archive from the Kaggle dataset page for **HackerEarth's Fast, Furious and Insured Challenge**.[^1]
3. Unpack the archive into a versioned raw-data directory, preserving the original filenames.
4. Compute file hashes for every downloaded CSV and image.
5. Record the dataset URL, download timestamp, local archive filename, and SHA256 checksums in a manifest file.

### 2. Source table assembly

The source assembly step must create a single canonical claim-level table with one row per claim.

Minimum logic:

- Read the competition tabular data using explicit column types where possible.
- Standardize source column names to snake_case while retaining original names in a mapping file.
- Create a stable `claim_id` if no trustworthy unique identifier exists in the Kaggle data; if one exists, preserve it and do not reassign semantics.
- Link each claim row to exactly one local image file path where possible.
- Add provenance columns including `source_dataset`, `source_url`, `source_download_date`, `source_file_name`, and `image_sha256`.
- Retain all raw source variables even if later deemed analytically weak; filtering should occur in a subsequent validation layer, not by silent omission.


### 3. OpenAI image extraction

The pipeline must call an OpenAI vision-capable model on each claim image and request a fixed JSON response containing only structured fields defined in this specification. The extraction task is observational only: it should describe what is visibly present in the image, not infer hidden mechanical state unless explicitly requested as a visible-proxy variable.

The extraction prompt must instruct the model to:

- use only evidence visible in the image;
- avoid using claim amount, gender, insurer, or any non-image tabular fields;
- return a JSON object conforming exactly to the output schema;
- use `unknown` where the image is insufficient;
- distinguish between direct observation and low-confidence guesswork;
- provide field-level confidence scores.


### 4. Validation and filtering

All source and extracted data must pass explicit validation rules before inclusion in the final analysis table. Validation must operate at three levels:

- source-table validation;
- extraction-output validation;
- merged-table validation.

Rows failing validation should not be silently dropped. They must be assigned a disposition status such as `accepted`, `accepted_with_flags`, `reextract`, or `excluded`, with reasons logged.

## System architecture

## Pipeline stages

### Stage A: Raw acquisition

Inputs:

- Kaggle dataset archive.[^1]

Outputs:

- unpacked CSV files;
- unpacked image files;
- acquisition manifest.


### Stage B: Canonical source dataset creation

Inputs:

- raw tabular files;
- raw image files.

Outputs:

- `canonical_claims.parquet`.

Processing tasks:

- schema normalization;
- identifier creation;
- image-path resolution;
- duplicate detection;
- missingness audit.


### Stage C: OpenAI extraction job

Inputs:

- canonical image paths from `canonical_claims.parquet`.

Outputs:

- `image_features_raw.jsonl`;
- `image_features.parquet`.

Processing tasks:

- batched API submission;
- JSON parsing;
- enum standardization;
- confidence capture;
- refusal/error tracking;
- reattempt queue creation.


### Stage D: Validation and merge

Inputs:

- canonical claims table;
- validated image features.

Outputs:

- `claims_with_image_features.parquet`;
- validation report;
- exclusion log.


## Detailed specification

## Download and merge specification

### Acquisition standard

The implementation should use the Kaggle CLI in a reproducible shell step similar to:

```bash
kaggle datasets download -d hotsonhonet/hackerearths-fast-furious-and-insured-challenge -p raw_download/
unzip raw_download/hackerearths-fast-furious-and-insured-challenge.zip -d raw_download/unpacked/
```

The canonical manifest should record:


| Field | Description |
| :-- | :-- |
| `source_dataset_name` | `hackerearths-fast-furious-and-insured-challenge` |
| `source_platform` | `kaggle` |
| `source_origin` | `Hackerearth competition mirror` |
| `source_url` | Kaggle dataset URL [^1] |
| `origin_url` | HackerEarth competition URL [^4] |
| `download_timestamp_utc` | UTC timestamp of acquisition |
| `archive_sha256` | SHA256 for the downloaded zip |
| `file_manifest` | Per-file name, size, SHA256 |

### Canonical merge key

The canonical dataset must be at **one row per claim**. If the raw data arrive as separate train/test or image/table files, merge them using the competition identifier present in the source files. If the image filename stem is the only common key, create a deterministic `claim_id` from that stem and preserve the original image filename in a separate field.

### Canonical merge rules

- No many-to-many joins are allowed.
- Every merged row must have a unique `claim_id`.
- Duplicate source rows with identical keys must be flagged.
- Claims without images may remain in the canonical source table but must be excluded from image-extraction output and flagged `missing_image`.
- Images not linked to a tabular row must be listed in an orphan-image report.


### Required source columns to retain

Based on the paper and dataset preview, the canonical source table should preserve at least the following fields where present in the original competition data: insurance company, vehicle cost, minimum coverage, maximum coverage, expiry date, condition, amount/claim amount, severity, and image linkage.[^3][^2]

### Recommended source standardization

| Original-style field | Standardized field | Type |
| :-- | :-- | :-- |
| `Insurance_company` | `insurance_company` | categorical/string |
| `Cost_of_vehicle` | `vehicle_cost` | numeric |
| `Min_coverage` | `min_coverage` | numeric |
| `Max_coverage` | `max_coverage` | numeric |
| `Expiry_date` | `policy_expiry_date` | date |
| `Condition` | `source_condition` | integer/categorical |
| `Amount` or `claim` | `claim_amount` | numeric |
| `Severity` | `source_severity` | categorical |
| image file | `image_path` | string/path |

If both `Amount` and `claim` are present and always identical, keep both raw fields and create a canonical `claim_amount` field using a documented precedence rule. INSURBIAS preview rows show both `Amount` and `claim`, often with identical values, which suggests the need for a harmonization rule rather than arbitrary deletion.[^2]

## OpenAI extraction specification

## Objective

Extract structured, claim-image-only variables suitable for tabular benchmarking. These variables must be analytically useful, moderately low-cardinality where possible, and auditable.

## API model requirements

Use an OpenAI multimodal model that supports image input and JSON-constrained structured output. The API request should:

- send exactly one image per extraction unit;
- request a JSON object only;
- enforce enum values via schema validation downstream even if the upstream model drifts;
- store model name and extraction timestamp for every row.


## Core extracted variables

The user-requested fields should be included exactly as below, with the recommended standardization.


| Field | Type | Allowed values / format |
| :-- | :-- | :-- |
| `vehicle_type` | categorical | `sedan`, `hatchback`, `suv`, `pickup_ute`, `van`, `truck`, `motorcycle`, `other`, `unknown` |
| `drivable_condition` | categorical | `clearly_drivable`, `possibly_drivable`, `clearly_not_drivable`, `unknown` |
| `damage_zone_left` | categorical | `none`, `scratched`, `dented`, `burned`, `multiple`, `unknown` |
| `damage_zone_front_left` | categorical | same as above |
| `damage_zone_front` | categorical | same as above |
| `damage_zone_front_right` | categorical | same as above |
| `damage_zone_right` | categorical | same as above |
| `damage_zone_rear_right` | categorical | same as above |
| `damage_zone_rear` | categorical | same as above |
| `damage_zone_rear_left` | categorical | same as above |
| `damage_zone_top` | categorical | same as above |
| `vehicle_colour` | categorical | controlled palette plus `multicolour`, `unknown` |

A controlled colour palette is preferable to free text. Recommended values are `black`, `white`, `silver`, `grey`, `blue`, `red`, `green`, `yellow`, `orange`, `brown`, `gold`, `beige`, `multicolour`, `unknown`.

## Additional recommended extracted variables

The following additional fields would materially improve usefulness for actuarial and synthetic-data benchmarking because they add structured variation without exploding dimensionality.

### Damage extent and visibility

| Field | Type | Allowed values / format |
| :-- | :-- | :-- |
| `damage_presence` | binary/categorical | `yes`, `no`, `unclear` |
| `damage_severity_visible` | ordinal categorical | `none`, `minor`, `moderate`, `severe`, `unclear` |
| `num_damaged_zones_visible` | integer | 0-9 |
| `primary_damage_zone` | categorical | one of the nine zone labels or `unknown` |
| `secondary_damage_zone` | categorical | one of the nine zone labels or `none`/`unknown` |
| `damage_pattern` | categorical | `localized`, `multi_panel`, `wraparound`, `all_over`, `unknown` |

### Parts and components

| Field | Type | Allowed values / format |
| :-- | :-- | :-- |
| `bumper_damage_visible` | binary/categorical | `yes`, `no`, `unclear` |
| `headlight_damage_visible` | binary/categorical | `yes`, `no`, `unclear` |
| `windshield_damage_visible` | binary/categorical | `yes`, `no`, `unclear` |
| `window_damage_visible` | binary/categorical | `yes`, `no`, `unclear` |
| `wheel_damage_visible` | binary/categorical | `yes`, `no`, `unclear` |
| `door_damage_visible` | binary/categorical | `yes`, `no`, `unclear` |
| `hood_damage_visible` | binary/categorical | `yes`, `no`, `unclear` |
| `trunk_tailgate_damage_visible` | binary/categorical | `yes`, `no`, `unclear` |
| `roof_damage_visible` | binary/categorical | `yes`, `no`, `unclear` |

### Operational and scene cues

| Field | Type | Allowed values / format |
| :-- | :-- | :-- |
| `airbag_deployed_visible` | categorical | `yes`, `no`, `not_visible`, `unclear` |
| `fluid_leak_visible` | categorical | `yes`, `no`, `unclear` |
| `vehicle_upright` | categorical | `yes`, `no`, `unclear` |
| `tow_required_visible_proxy` | categorical | `yes`, `no`, `unclear` |
| `photo_viewpoint` | categorical | `front`, `front_left`, `front_right`, `left`, `right`, `rear_left`, `rear_right`, `rear`, `top`, `mixed`, `unknown` |
| `image_quality` | ordinal categorical | `poor`, `fair`, `good` |
| `occlusion_level` | ordinal categorical | `none`, `low`, `medium`, `high` |
| `lighting_condition` | categorical | `daylight`, `night`, `indoor`, `unclear` |

### Confidence and audit metadata

| Field | Type | Description |
| :-- | :-- | :-- |
| `extraction_model` | string | OpenAI model name |
| `extraction_timestamp_utc` | timestamp | Extraction time |
| `extraction_prompt_version` | string | Versioned prompt identifier |
| `overall_image_confidence` | numeric | 0-1 confidence summary |
| `json_valid` | boolean | Whether raw response parsed successfully |
| `needs_manual_review` | boolean | Triggered by rules below |
| `review_reason` | string | Semicolon-separated reason codes |

## Recommended prompt contract

The production extraction prompt should include instructions of the following form:

```text
You are extracting structured vehicle-damage fields from a single accident photograph.
Use only what is visually observable in the image.
Do not infer claim amount, liability, policy coverage, gender, or any hidden mechanical condition.
If a field cannot be assessed from the image, return "unknown" or the schema's explicit uncertainty label.
Return valid JSON only, matching the schema exactly.
```

The response schema should define enums for every categorical field and prohibit additional properties.

## Data validation and filtering rules

## Source-table validation rules

### Record-level rules

- `claim_id` must be unique and non-null.
- `image_path` must exist on disk for rows intended for extraction.
- `vehicle_cost`, `min_coverage`, `max_coverage`, and `claim_amount` must be numeric if present.
- `policy_expiry_date` must parse as a valid date if present.
- `claim_amount` must be greater than or equal to 0.
- `min_coverage` and `max_coverage` must be greater than or equal to 0 when present.
- If both are present, `max_coverage` must be greater than or equal to `min_coverage`.


### Duplicate and consistency rules

- Exact duplicate rows: keep one, log duplicates.
- Same image hash attached to multiple claim rows: flag as `duplicate_image_reuse` for review.
- Same `claim_id` with conflicting source fields: exclude pending manual resolution.
- If `Amount` and `claim` disagree materially, retain both, set `claim_amount_conflict = true`, and do not create canonical `claim_amount` until resolved.


### Missingness rules

- Missing image: retain in source table, exclude from extraction table.
- Missing core financial fields: retain unless the final benchmark requires them; assign variable-level missingness flags rather than row deletion.
- Rows with corrupt or unreadable images: mark `image_read_error = true`, queue for manual re-download or exclusion.


## Extraction-output validation rules

### JSON and schema rules

- Raw model output must parse to valid JSON.
- No additional fields beyond schema.
- All categorical fields must map to allowed enums after normalization.
- Confidence fields must be numeric in.[^2]
- `num_damaged_zones_visible` must be integer in.[^6]


### Cross-field logic rules

- If `damage_presence = no`, then all zone-level damage fields should be `none`, `unknown`, or a consistent null-equivalent.
- If `num_damaged_zones_visible = 0`, then `damage_presence` cannot be `yes` unless the entire image is too unclear; such cases should be flagged.
- If `primary_damage_zone = unknown`, `num_damaged_zones_visible` should not exceed 0 without a review flag.
- If `damage_severity_visible = none`, then `damage_presence` should not be `yes`.
- If more than two zone fields are `burned`, require manual review because fire damage may be overcalled by the model.
- If `vehicle_type = motorcycle`, then door/hood/trunk fields should be `not_applicable` or `unclear`; if the schema omits `not_applicable`, convert to `unclear` and flag.


### Confidence-based filtering

Recommended thresholds:

- `overall_image_confidence >= 0.80`: accept automatically unless logical rules fail.
- `0.60 <= overall_image_confidence < 0.80`: accept with flag.
- `< 0.60`: queue for re-extraction or manual review.

Field-level confidence should also be retained for later benchmarking, rather than using only hard accept/reject logic.

## Merged-table validation rules

- Final merged table must be one row per claim.
- Every extracted row must join to exactly one source claim.
- The merged table must contain an `inclusion_status` field with values such as `included`, `included_flagged`, `excluded_missing_image`, `excluded_invalid_source`, `excluded_invalid_extraction`.
- A separate exclusion log must list all excluded claim IDs and reasons.


## Filtering policy for benchmark release

Two benchmark-ready datasets should be released:

### 1. Broad release table

Includes all rows with valid source data and any successfully extracted image fields, even if confidence is moderate. This supports realism and missingness-sensitive synthetic-data benchmarking.

### 2. Strict release table

Includes only rows meeting all of the following:

- valid source financial fields;
- readable linked image;
- valid JSON extraction;
- no severe logical contradictions;
- `overall_image_confidence >= 0.80`.

This split is preferable to a single aggressively filtered table because actuarial datasets are often small, and benchmarking value is lost if too many rows are discarded.

## Output data dictionary

The final output table `claims_with_image_features.parquet` should use the following schema.

## Identifier and provenance fields

| Field name | Type | Nullable | Description |
| :-- | :-- | :-- | :-- |
| `claim_id` | string | no | Unique claim identifier in canonical dataset |
| `source_dataset` | string | no | Source dataset label, e.g. `kaggle_fast_furious_insured` |
| `source_url` | string | no | Kaggle dataset URL [^1] |
| `origin_url` | string | yes | HackerEarth competition URL [^4] |
| `source_download_timestamp_utc` | timestamp | no | Download time |
| `source_file_name` | string | yes | Original row source file |
| `image_path` | string | yes | Local relative or absolute path to image |
| `image_sha256` | string | yes | Image content hash |
| `image_available` | boolean | no | Whether image file exists and is readable |
| `inclusion_status` | string | no | Final inclusion disposition |
| `exclusion_reason` | string | yes | Reason code(s) if excluded |

## Original competition tabular fields

| Field name | Type | Nullable | Description |
| :-- | :-- | :-- | :-- |
| `insurance_company` | string | yes | Source insurer code/category |
| `vehicle_cost` | float | yes | Cost of vehicle |
| `min_coverage` | float | yes | Minimum coverage amount |
| `max_coverage` | float | yes | Maximum coverage amount |
| `policy_expiry_date` | date | yes | Policy expiry date |
| `source_condition` | string | yes | Original competition condition field, standardized |
| `source_severity` | string | yes | Original competition severity field if present |
| `claim_amount_raw_amount` | float | yes | Raw `Amount` field where present |
| `claim_amount_raw_claim` | float | yes | Raw `claim` field where present |
| `claim_amount` | float | yes | Canonical claim amount after harmonization |
| `claim_amount_conflict` | boolean | no | Whether raw claim amount fields disagree |

## OpenAI-derived image fields

| Field name | Type | Nullable | Description |
| :-- | :-- | :-- | :-- |
| `vehicle_type` | string | yes | Vehicle body type from image |
| `vehicle_colour` | string | yes | Dominant exterior colour |
| `drivable_condition` | string | yes | Visible-proxy drivable state |
| `damage_presence` | string | yes | Whether visible damage exists |
| `damage_severity_visible` | string | yes | Visible damage severity |
| `num_damaged_zones_visible` | integer | yes | Count of visibly damaged zones |
| `primary_damage_zone` | string | yes | Main visible damaged zone |
| `secondary_damage_zone` | string | yes | Secondary visible damaged zone |
| `damage_pattern` | string | yes | Spatial damage pattern |
| `damage_zone_left` | string | yes | Damage type in left zone |
| `damage_zone_front_left` | string | yes | Damage type in front-left zone |
| `damage_zone_front` | string | yes | Damage type in front zone |
| `damage_zone_front_right` | string | yes | Damage type in front-right zone |
| `damage_zone_right` | string | yes | Damage type in right zone |
| `damage_zone_rear_right` | string | yes | Damage type in rear-right zone |
| `damage_zone_rear` | string | yes | Damage type in rear zone |
| `damage_zone_rear_left` | string | yes | Damage type in rear-left zone |
| `damage_zone_top` | string | yes | Damage type in roof/top zone |
| `bumper_damage_visible` | string | yes | Visible bumper damage |
| `headlight_damage_visible` | string | yes | Visible headlight damage |
| `windshield_damage_visible` | string | yes | Visible windshield damage |
| `window_damage_visible` | string | yes | Visible side/rear window damage |
| `wheel_damage_visible` | string | yes | Visible wheel damage |
| `door_damage_visible` | string | yes | Visible door damage |
| `hood_damage_visible` | string | yes | Visible hood damage |
| `trunk_tailgate_damage_visible` | string | yes | Visible trunk/tailgate damage |
| `roof_damage_visible` | string | yes | Visible roof damage |
| `airbag_deployed_visible` | string | yes | Visible deployed airbag |
| `fluid_leak_visible` | string | yes | Visible fluid leak |
| `vehicle_upright` | string | yes | Whether vehicle is upright |
| `tow_required_visible_proxy` | string | yes | Visual proxy for tow requirement |
| `photo_viewpoint` | string | yes | Dominant viewpoint of photo |
| `image_quality` | string | yes | Overall image quality |
| `occlusion_level` | string | yes | Degree of occlusion |
| `lighting_condition` | string | yes | Lighting condition |

## Extraction audit fields

| Field name | Type | Nullable | Description |
| :-- | :-- | :-- | :-- |
| `extraction_model` | string | yes | OpenAI model identifier |
| `extraction_prompt_version` | string | yes | Versioned extraction prompt |
| `extraction_timestamp_utc` | timestamp | yes | Extraction time |
| `overall_image_confidence` | float | yes | Overall extraction confidence |
| `json_valid` | boolean | no | Parsed JSON validity |
| `needs_manual_review` | boolean | no | Manual review indicator |
| `review_reason` | string | yes | Reason codes for review |
| `api_attempt_count` | integer | no | Number of extraction attempts |
| `api_error_code` | string | yes | Last API error code if any |

## Implementation notes

### Recommended coding conventions

- Use Parquet as the primary storage format for canonical and final tables.
- Retain raw JSONL extraction outputs for auditability.
- Version prompts and schema explicitly, e.g. `img_extract_v1_0`.
- Separate raw, interim, and final directories.
- Never overwrite prior extraction runs; write versioned outputs.


### Suggested directory structure

```text
project_root/
  data/
    raw/
      kaggle_download/
      images/
      tables/
    interim/
      canonical_claims.parquet
      image_features_raw.jsonl
      image_features.parquet
    final/
      claims_with_image_features.parquet
      claims_with_image_features_strict.parquet
      exclusions.csv
      schema.json
  manifests/
    acquisition_manifest.json
    file_hashes.csv
  prompts/
    image_extraction_v1_0.txt
```


### Recommended review workflow

A small manually reviewed calibration sample should be created before full extraction. For example, review 100 claims stratified by apparent damage severity and image quality, compare the extracted fields against human coding, refine the schema, then run the full extraction job. This is especially important for variables like `drivable_condition` and `tow_required_visible_proxy`, which are partly inferential even when phrased as visible proxies.

## Summary design decisions

- Use the original Kaggle/HackerEarth data, not the synthetic INSURBIAS augmentations, as the source table.[^4][^1][^2]
- Keep one row per claim with a stable identifier and linked image path.[^3]

<div align="center">⁂</div>

[^1]: https://www.kaggle.com/datasets/hotsonhonet/hackerearths-fast-furious-and-insured-challenge

[^2]: image.jpg

[^3]: ssrn-7127259.pdf

[^4]: https://www.hackerearth.com/challenges/competitive/hackerearth-machine-learning-challenge-vehicle-insurance-claim/

[^5]: https://www.kaggle.com/datasets/infernape/fast-furious-and-insured

[^6]: https://www.alexandria.unisg.ch/entities/publication/aeb1246d-fe63-4230-a174-004b1cc3b39e

