# Data Dictionary — Insurance Motor Claims

The pipeline emits two tables. Which one you want depends on whether you are **using** the data or **auditing** it.

| Table | Files | Columns | Use this when |
| :-- | :-- | :-- | :-- |
| **Analysis table** *(primary)* | `data/final/insurance_motor_claims.{csv,parquet}`<br>`data/final/insurance_motor_claims_strict.{csv,parquet}` | 43 | You want an ordinary data table: identifier, numerics, a date, and categoricals. Nothing else. |
| **Audited table** | `data/final/claims_with_image_features.{csv,parquet}`<br>`data/final/claims_with_image_features_strict.{csv,parquet}` | 96 | You need provenance, hashes, confidences, validation flags or extraction metadata. |

Both are one row per claim, keyed on `claim_id`, and join to each other directly. In each pair, the `_strict` file is the high-confidence subset — see [Release tables](#release-tables).

- **Grain:** one row per insurance claim.
- **Primary key:** `claim_id` (unique, non-null).
- **Provenance:** see [`data-provenance.md`](data-provenance.md).
- **Machine-readable schema** for the audited table: `data/final/claims_with_image_features.schema.json`.

> **Critical caveat before use.** The policy and claim fields are original competition data. **Every field describing the vehicle or its damage is a model-generated observation of a photograph, not ground truth.** They carry the error characteristics of a vision model and must not be treated as adjuster-verified labels. See [Known limitations](#known-limitations).

---

# Part I — Analysis table (43 columns)

`insurance_motor_claims.csv` / `.parquet`. Contains only claim attributes: 1 identifier, 5 numeric, 1 date, 36 categorical. No provenance, no hashes, no confidence scores, no extraction metadata, no boolean indicator or sentinel-marker columns, and no all-null columns.

Everything omitted is still available in the audited table, joinable on `claim_id`.

| # | Column | Type | Nullable | Description |
| :-- | :-- | :-- | :-- | :-- |
| 1 | `claim_id` | string | no | Unique claim identifier. Join key; drop it before modelling. |
| 2 | `insurance_company` | categorical (11) | yes | Anonymised insurer code. [Levels](#enum-insurance_company) |
| 3 | `vehicle_cost` | float | yes | Stated cost of the insured vehicle. Unitless. |
| 4 | `min_coverage` | float | yes | Minimum coverage amount on the policy. Unitless. |
| 5 | `max_coverage` | float | yes | Maximum coverage amount on the policy. Unitless. |
| 6 | `policy_expiry_date` | date | yes | Policy expiry date. |
| 7 | `condition` | categorical (2) | yes | **Target 1.** Damage indicator, `0`/`1`. Null on the 600 unlabelled test rows. [Levels](#enum-source_condition) |
| 8 | `claim_amount` | float | yes | **Target 2.** Claim amount, ≥ 0. Unitless. Null on the test rows and where the source value was a missing-data placeholder. |
| 9 | `vehicle_type` | categorical (9) | yes | Vehicle body type. [Levels](#31-vehicle-description) |
| 10 | `vehicle_colour` | categorical (14) | yes | Dominant exterior colour. [Levels](#31-vehicle-description) |
| 11 | `drivable_condition` | categorical (4) | yes | Visible-proxy drivability. Ordinal. [Levels](#31-vehicle-description) |
| 12 | `damage_presence` | categorical (3) | yes | Whether damage is visible: `yes`/`no`/`unclear`. |
| 13 | `damage_severity_visible` | categorical (5) | yes | Visible severity. Ordinal. [Levels](#32-damage-summary) |
| 14 | `num_damaged_zones` | integer | yes | Count of the nine zones showing damage, 0–9. Recomputed from the zone columns, so it can never contradict them. |
| 15 | `primary_damage_zone` | categorical (10) | yes | Worst-damaged zone. [Levels](#32-damage-summary) |
| 16 | `secondary_damage_zone` | categorical (11) | yes | Second worst-damaged zone. [Levels](#32-damage-summary) |
| 17 | `damage_pattern` | categorical (5) | yes | Spatial damage pattern. [Levels](#32-damage-summary) |
| 18–26 | `damage_zone_*` | categorical (6) | yes | Damage type per zone: `left`, `front_left`, `front`, `front_right`, `right`, `rear_right`, `rear`, `rear_left`, `top`. [Levels](#33-per-zone-damage) |
| 27–35 | `*_damage_visible` | categorical (3) | yes | Damage per part: bumper, headlight, windshield, window, wheel, door, hood, trunk/tailgate, roof. `yes`/`no`/`unclear`. [Detail](#34-part-level-damage) |
| 36 | `airbag_deployed_visible` | categorical (4) | yes | `yes`/`no`/`not_visible`/`unclear`. |
| 37 | `fluid_leak_visible` | categorical (3) | yes | `yes`/`no`/`unclear`. |
| 38 | `vehicle_upright` | categorical (3) | yes | `yes`/`no`/`unclear`. |
| 39 | `tow_required_visible_proxy` | categorical (3) | yes | `yes`/`no`/`unclear`. Visible proxy only. |
| 40 | `photo_viewpoint` | categorical (11) | yes | Camera viewpoint. [Levels](#35-operational-and-scene-cues) |
| 41 | `image_quality` | categorical (3) | yes | `poor` < `fair` < `good`. Ordinal. |
| 42 | `occlusion_level` | categorical (4) | yes | `none` < `low` < `medium` < `high`. Ordinal. |
| 43 | `lighting_condition` | categorical (4) | yes | `daylight`/`night`/`indoor`/`unclear`. |

Full semantics for every level are in [Part II §3](#3-openai-derived-image-fields); the analysis table uses exactly the same level sets.

### Notes on reading this table

**Uncertainty labels are real levels, not missing values.** `unknown`, `unclear` and `not_visible` are retained rather than converted to null, because they carry information a null would destroy. In particular, `unknown` on a `damage_zone_*` column means *that zone is not visible in the photograph* — it is a statement about camera framing, not about damage. Recoding it to `none` will systematically understate damage.

**Nulls mean genuinely absent data**: the unlabelled test split's targets, the source columns the competition published as blank, and the one placeholder claim amount.

**Ordinal columns are stored unordered.** `damage_severity_visible`, `image_quality`, `occlusion_level` and `drivable_condition` have a natural order, but each also carries an uncertainty label that does not belong anywhere on that scale, so imposing a categorical order would misrepresent it. The intended orders are given in [§3](#3-openai-derived-image-fields) and in `ORDINAL_ORDERS` in `src/ffi_pipeline/schema.py`.

**In Parquet**, categoricals are stored as pandas `category` dtype with the full declared level set, so levels that happen not to occur in a given release still exist. In CSV they are plain strings.

---

# Part II — Audited table (96 columns)

`claims_with_image_features.csv` / `.parquet`. The analysis table plus the full audit trail. Columns fall into five groups:

1. [Identifier and provenance](#1-identifier-and-provenance-fields)
2. [Original competition tabular fields](#2-original-competition-tabular-fields)
3. [OpenAI-derived image fields](#3-openai-derived-image-fields)
4. [Extraction audit fields](#4-extraction-audit-fields)
5. [Field-level confidence fields](#5-field-level-confidence-fields)

---

## 1. Identifier and provenance fields

| Column | Type | Nullable | Description | Validation rule |
| :-- | :-- | :-- | :-- | :-- |
| `claim_id` | string | no | Unique claim identifier, derived deterministically from the image filename stem (e.g. image `img_4513976.jpg` → `img_4513976`). The competition data ship no explicit claim key, so this stem is the only stable identifier. | Non-null; unique across the table; matches `^img_\d+$`. |
| `source_dataset` | string | no | Source dataset label. Constant `kaggle_fast_furious_insured`. | Equals the constant. |
| `source_url` | string | no | Kaggle dataset URL the data were downloaded from. | Non-null, valid URL. |
| `origin_url` | string | yes | HackerEarth competition URL that the Kaggle dataset mirrors. | Valid URL if present. |
| `source_download_timestamp_utc` | timestamp (µs, UTC) | no | UTC time the raw archive was acquired locally. | Non-null; not in the future. |
| `source_file_name` | string | yes | Original competition file the row came from. | Enum: `train.csv`, `test.csv`. |
| `source_split` | string | no | Competition split the row belongs to. | Enum: `train`, `test`. |
| `image_file_name` | string | yes | Original image filename exactly as published (the raw `Image_path` value). | Non-null where an image exists. |
| `image_path` | string | yes | Project-relative POSIX path to the local image file, e.g. `source-data/trainImages/img_4513976.jpg`. | File must exist on disk where `image_available` is true. |
| `image_sha256` | string | yes | SHA256 of the image file contents. Enables integrity checking and duplicate detection. | 64 lowercase hex characters. |
| `image_bytes` | int64 | yes | Image file size in bytes. | ≥ 0. |
| `image_width` | int64 | yes | Image width in pixels. | > 0 where `image_available`. |
| `image_height` | int64 | yes | Image height in pixels. | > 0 where `image_available`. |
| `image_available` | boolean | no | Whether the image file exists **and** decoded successfully as an image. | Non-null. |
| `image_read_error` | boolean | no | Whether the file exists but could not be decoded (truncated/corrupt). | Non-null; cannot be true when `image_available` is true. |
| `duplicate_image_reuse` | boolean | no | Whether this image hash is attached to more than one claim row. **See [Known limitations](#known-limitations) — this is material.** | Non-null. |
| `inclusion_status` | string | no | Final inclusion disposition. | Enum below. |
| `exclusion_reason` | string | yes | Semicolon-separated reason codes. Populated only when `inclusion_status` starts with `excluded_`. | Null unless excluded. |

### Enum: `source_split`

| Value | Meaning |
| :-- | :-- |
| `train` | Labelled competition training split; `source_condition` and `claim_amount_raw_amount` are populated. |
| `test` | Unlabelled competition hold-out; the target columns were never published, so `source_condition` and all claim-amount columns are null. |

### Enum: `inclusion_status`

| Value | Meaning |
| :-- | :-- |
| `included` | Passed all source and extraction validation with no flags raised. |
| `included_flagged` | Included, but at least one non-fatal review rule fired. Inspect `review_reason`. |
| `excluded_missing_image` | No readable image, so no extraction was possible. |
| `excluded_invalid_source` | Failed a fatal source-table rule (see [Source validation](#source-table-validation-rules)). |
| `excluded_invalid_extraction` | Extraction failed, returned unparseable JSON, or violated a fatal schema rule. |

Only `included` and `included_flagged` rows appear in the release tables; excluded claims are listed in `data/final/exclusions.csv`.

---

## 2. Original competition tabular fields

These reproduce the published competition columns. Values are unmodified except where explicitly noted.

| Column | Type | Nullable | Original column | Description | Validation rule |
| :-- | :-- | :-- | :-- | :-- | :-- |
| `insurance_company` | string | yes | `Insurance_company` | Anonymised insurer code. The competition published no key mapping codes to real insurers. | Enum below. |
| `vehicle_cost` | float64 | yes | `Cost_of_vehicle` | Stated cost of the insured vehicle, in unspecified currency units. | ≥ 0 if present. |
| `min_coverage` | float64 | yes | `Min_coverage` | Minimum coverage amount on the policy. | ≥ 0 if present. |
| `max_coverage` | float64 | yes | `Max_coverage` | Maximum coverage amount on the policy. | ≥ 0 if present; ≥ `min_coverage` when both present. |
| `policy_expiry_date` | date32 | yes | `Expiry_date` | Policy expiry date. Published as `YYYY-MM-DD`. Dates run into the future relative to the competition date; treat as synthetic-ish, not calendar-anchored. | Must parse as a valid date. |
| `source_condition` | string | yes | `Condition` | Competition target 1 — binary damage indicator. Held as a string to preserve its categorical nature and to allow a true null on the unlabelled test split. | Enum: `0`, `1`. Null for all `test` rows. |
| `source_severity` | string | yes | `Severity` | Documented in the specification but **absent from the released Kaggle data**. Retained as an all-null column for schema stability across data revisions. | Always null in this release. |
| `claim_amount_raw_amount` | float64 | yes | `Amount` | Competition target 2 — the raw claim amount **exactly as published, sentinels included**. Preserved unmodified for audit. | None (deliberately unvalidated). |
| `claim_amount_raw_claim` | float64 | yes | `claim` | A `claim` column appears in some downstream derivatives but is **absent from the released Kaggle data**. All-null here; retained so a future release containing both amount columns merges correctly. | Always null in this release. |
| `claim_amount` | float64 | yes | derived | **Canonical claim amount** after harmonisation. Precedence: `Amount`, else `claim`. Set to null when the value is a missing-data sentinel, or when the two raw columns conflict. | ≥ 0 if present. |
| `claim_amount_conflict` | boolean | no | derived | Whether `Amount` and `claim` disagree by more than 0.005. Always false in this release, since `claim` is absent. | Non-null. |
| `claim_amount_sentinel` | boolean | no | derived | Whether the raw `Amount` was the `-999` missing-value sentinel. | Non-null. |
| `source_missing_fields` | string | yes | derived | Semicolon-separated list of source columns that were null for this row, from: `insurance_company`, `vehicle_cost`, `min_coverage`, `max_coverage`, `policy_expiry_date`, `claim_amount`. | Null when nothing is missing. |

### Enum: `insurance_company`

Eleven anonymised codes, identical in both splits:

`A`, `AA`, `AC`, `B`, `BB`, `BC`, `BQ`, `C`, `DA`, `O`, `RE`

### Enum: `source_condition`

| Value | Meaning |
| :-- | :-- |
| `0` | Claim assessed as not damaged. In the training split these rows have `claim_amount` exactly `0`. |
| `1` | Claim assessed as damaged. |
| *(null)* | Test split — the label was never published. |

### Claim-amount harmonisation rule

The published `Amount` column contains a single `-999` value, on a training row whose `Condition` is `1`. `-999` is a conventional missing-data placeholder, not a negative claim, so:

- `claim_amount_raw_amount` keeps the literal `-999` for audit;
- `claim_amount` is set to **null**;
- `claim_amount_sentinel` is set to **true**;
- the review code `claim_amount_sentinel_missing` is added to `review_reason`.

This keeps the "`claim_amount` ≥ 0" validation rule meaningful instead of failing it on a known placeholder. The behaviour is controlled by `TREAT_SENTINELS_AS_MISSING` and `NUMERIC_MISSING_SENTINELS` in `src/ffi_pipeline/config.py`.

The 99 training rows with `Amount == 0` are **genuine zeros**, not sentinels: they correspond exactly to the 99 rows with `Condition == 0`. They are retained as zeros.

---

## 3. OpenAI-derived image fields

Every column in this group is produced by a single vision-model call per claim image, constrained by a strict JSON schema. All are nullable: a null means no successful extraction exists for that row.

**These fields describe only what is visible in one photograph.** The extraction prompt forbids the model from using or inferring claim amount, liability, coverage, driver characteristics, or hidden mechanical state.

### 3.1 Vehicle description

| Column | Type | Description | Validation rule |
| :-- | :-- | :-- | :-- |
| `vehicle_type` | string | Vehicle body type. | Enum below. |
| `vehicle_colour` | string | Dominant exterior colour. | Enum below. |
| `drivable_condition` | string | **Visible proxy** for whether the vehicle could be driven away. Ordinal. | Enum below. |

**Enum: `vehicle_type`** — `sedan`, `hatchback`, `suv`, `pickup_ute`, `van`, `truck`, `motorcycle`, `other`, `unknown`

**Enum: `vehicle_colour`** — `black`, `white`, `silver`, `grey`, `blue`, `red`, `green`, `yellow`, `orange`, `brown`, `gold`, `beige`, `multicolour`, `unknown`

A controlled palette is used in preference to free text so the column stays low-cardinality and joinable. `multicolour` covers liveries, wraps and two-tone paint; `unknown` covers images too dark, small or occluded to judge.

**Enum: `drivable_condition`** (ordinal, ascending drivability)

| Value | Meaning |
| :-- | :-- |
| `clearly_not_drivable` | Visible structural evidence prevents driving: wheel/suspension displacement, severe deformation, vehicle not upright. |
| `possibly_drivable` | Damage that may or may not prevent driving. |
| `clearly_drivable` | Only cosmetic damage, or no damage, visible. |
| `unknown` | The photograph cannot support a judgement. |

### 3.2 Damage summary

| Column | Type | Description | Validation rule |
| :-- | :-- | :-- | :-- |
| `damage_presence` | string | Whether any damage is visible. | Enum: `yes`, `no`, `unclear`. |
| `damage_severity_visible` | string | Overall visible severity. Ordinal. | Enum below. |
| `num_damaged_zones_visible` | int64 | Count of the nine zones showing visible damage, **as reported by the model**. | Integer in [0, 9]; should equal `num_damaged_zones_derived` (violations flagged `zone_count_mismatch`). |
| `num_damaged_zones_derived` | int64 | The same count **recomputed during validation** from the nine `damage_zone_*` columns. Always internally consistent with those columns. Prefer this column when you need a count that cannot contradict the zone fields. | Integer in [0, 9]. |
| `primary_damage_zone` | string | Worst-damaged zone. | Enum: the nine zone labels, or `unknown`. |
| `secondary_damage_zone` | string | Second worst-damaged zone. | Enum: the nine zone labels, `none`, or `unknown`. Must not equal `primary_damage_zone`. |
| `damage_pattern` | string | Spatial pattern of the damage. | Enum below. |

**Enum: `damage_severity_visible`** (ordinal) — `none` < `minor` < `moderate` < `severe`, plus `unclear` (outside the order)

| Value | Meaning |
| :-- | :-- |
| `none` | No damage visible. |
| `minor` | Cosmetic only: scuffs, light scratches, small dents. |
| `moderate` | Clear panel damage, but the vehicle's structure appears intact. |
| `severe` | Major deformation, structural intrusion, fire, or rollover. |
| `unclear` | Severity cannot be judged from the photograph. |

**Enum: `damage_pattern`**

| Value | Meaning |
| :-- | :-- |
| `localized` | Damage confined to a single zone. |
| `multi_panel` | Damage across two or more adjacent panels. |
| `wraparound` | Damage continuing around a corner of the vehicle. |
| `all_over` | Damage distributed across most of the vehicle. |
| `unknown` | Pattern cannot be judged. |

**Enum: the nine damage zones** — used by `primary_damage_zone`, `secondary_damage_zone` and the `damage_zone_*` column names:

`left`, `front_left`, `front`, `front_right`, `right`, `rear_right`, `rear`, `rear_left`, `top`

Zones are oriented **from the vehicle's own perspective**: a car photographed head-on has its `front_left` zone on the viewer's right.

### 3.3 Per-zone damage

Nine columns, one per zone, all sharing one enum:

`damage_zone_left`, `damage_zone_front_left`, `damage_zone_front`, `damage_zone_front_right`, `damage_zone_right`, `damage_zone_rear_right`, `damage_zone_rear`, `damage_zone_rear_left`, `damage_zone_top`

**Enum: zone damage type**

| Value | Meaning |
| :-- | :-- |
| `none` | Zone is visible in the photograph and undamaged. |
| `scratched` | Surface scuffs, paint transfer or light abrasion only. |
| `dented` | Deformation, crumpling, crushing or panel displacement. |
| `burned` | Fire, scorching, soot or melted material. |
| `multiple` | Two or more distinct damage types in the same zone. |
| `unknown` | Zone is **not visible** in this photograph, or cannot be judged. |

> A zone that is simply out of frame is `unknown`, never `none`. Because most claim photographs show one or two sides of a vehicle, `unknown` is the expected majority value for most zone columns — it encodes camera framing, not absence of damage. Do not impute `unknown` to `none`.

The values counted as damaged for `num_damaged_zones_visible` are `scratched`, `dented`, `burned`, `multiple`.

### 3.4 Part-level damage

Nine binary-style columns, each with enum `yes`, `no`, `unclear`:

| Column | Part |
| :-- | :-- |
| `bumper_damage_visible` | Bumper |
| `headlight_damage_visible` | Headlights |
| `windshield_damage_visible` | Windshield |
| `window_damage_visible` | Side or rear windows |
| `wheel_damage_visible` | Wheels or tyres |
| `door_damage_visible` | Doors |
| `hood_damage_visible` | Hood / bonnet |
| `trunk_tailgate_damage_visible` | Trunk / boot or tailgate |
| `roof_damage_visible` | Roof |

`unclear` means the part is not visible or cannot be judged — it is not a "maybe damaged" value.

**Motorcycle rule.** The schema deliberately has no `not_applicable` level. When `vehicle_type == 'motorcycle'`, the five inapplicable columns (`door_damage_visible`, `hood_damage_visible`, `trunk_tailgate_damage_visible`, `roof_damage_visible`, `windshield_damage_visible`) are coerced to `unclear` and the row is flagged `motorcycle_parts_not_applicable`. Treat `unclear` on those columns as structurally missing, not as uncertainty, for motorcycles.

### 3.5 Operational and scene cues

| Column | Type | Description | Enum |
| :-- | :-- | :-- | :-- |
| `airbag_deployed_visible` | string | Whether a deployed airbag is visible. | `yes`, `no`, `not_visible`, `unclear` |
| `fluid_leak_visible` | string | Whether leaking or pooled vehicle fluid is visible. | `yes`, `no`, `unclear` |
| `vehicle_upright` | string | Whether the vehicle rests upright on its wheels. | `yes`, `no`, `unclear` |
| `tow_required_visible_proxy` | string | **Visible proxy** for whether the vehicle would need towing. | `yes`, `no`, `unclear` |
| `photo_viewpoint` | string | Dominant camera viewpoint relative to the vehicle. | `front`, `front_left`, `front_right`, `left`, `right`, `rear_left`, `rear_right`, `rear`, `top`, `mixed`, `unknown` |
| `image_quality` | string | Overall photographic quality. Ordinal. | `poor` < `fair` < `good` |
| `occlusion_level` | string | Degree to which the vehicle is occluded. Ordinal. | `none` < `low` < `medium` < `high` |
| `lighting_condition` | string | Lighting under which the photograph was taken. | `daylight`, `night`, `indoor`, `unclear` |

`airbag_deployed_visible` distinguishes `no` (cabin visible, airbags not deployed) from `not_visible` (cabin interior not shown at all) — a distinction that matters, because most exterior claim photographs cannot show airbag state.

`drivable_condition` and `tow_required_visible_proxy` are the two most inferential columns in the table even though they are phrased as visible proxies. They are the priority targets of the calibration review workflow, and the columns most likely to need recalibration if the extraction model changes.

---

## 4. Extraction audit fields

| Column | Type | Nullable | Description | Validation rule |
| :-- | :-- | :-- | :-- | :-- |
| `extraction_model` | string | yes | OpenAI model identifier used, e.g. `gpt-5.4-mini`. | Non-null where an extraction exists. |
| `extraction_prompt_version` | string | yes | Versioned prompt identifier, e.g. `img_extract_v1_0`. Matches a file in `prompts/`. | Non-null where an extraction exists. |
| `extraction_timestamp_utc` | timestamp (µs, UTC) | yes | UTC time the response was received. | Not in the future. |
| `overall_image_confidence` | float64 | yes | Model's overall confidence in the extraction. | In [0, 1]. |
| `confidence_band` | string | yes | Banding of `overall_image_confidence`. | Enum below. |
| `json_valid` | boolean | no | Whether the raw response parsed as schema-valid JSON. | Non-null. |
| `enum_coerced` | boolean | no | Whether any categorical value had to be normalised onto an allowed level during validation. | Non-null. |
| `needs_manual_review` | boolean | no | Whether any review-worthy rule fired (extraction **or** source). Purely informational codes do not set it — see the note below. | Non-null; true exactly when `inclusion_status = 'included_flagged'`. |
| `review_reason` | string | yes | Semicolon-separated review reason codes. | See [reason codes](#review-reason-codes). |
| `extraction_disposition` | string | yes | Disposition assigned by extraction validation. | Enum below. |
| `api_attempt_count` | int64 | no | Number of API attempts made for this image. | ≥ 0. |
| `api_error_code` | string | yes | Last API error code encountered, if any. | Null on clean success. |
| `api_input_tokens` | int64 | yes | Input tokens billed for the successful attempt. | ≥ 0. |
| `api_output_tokens` | int64 | yes | Output tokens billed for the successful attempt. | ≥ 0. |

### Enum: `confidence_band`

| Value | Range | Handling |
| :-- | :-- | :-- |
| `high` | `overall_image_confidence` ≥ 0.80 | Accepted automatically unless a logical rule fails. |
| `moderate` | 0.60 ≤ confidence < 0.80 | Accepted with the `moderate_confidence` flag. |
| `low` | confidence < 0.60 | Queued for re-extraction or manual review; excluded from the strict release. |

### Enum: `extraction_disposition`

| Value | Meaning |
| :-- | :-- |
| `accepted` | Valid, no review rules fired. |
| `accepted_with_flags` | Valid, but at least one review rule fired. |
| `reextract` | Confidence below 0.60; re-extraction or human coding recommended. |
| `excluded` | A fatal extraction rule failed (invalid JSON, out-of-range values). |

---

## 5. Field-level confidence fields

Fifteen `conf_*` columns, each a float in [0, 1], nullable:

`conf_vehicle_type`, `conf_vehicle_colour`, `conf_drivable_condition`, `conf_damage_presence`, `conf_damage_severity_visible`, `conf_num_damaged_zones_visible`, `conf_primary_damage_zone`, `conf_damage_pattern`, `conf_damage_zones`, `conf_parts`, `conf_airbag_deployed_visible`, `conf_fluid_leak_visible`, `conf_vehicle_upright`, `conf_tow_required_visible_proxy`, `conf_photo_viewpoint`

Two are grouped rather than per-column, to keep the response compact: `conf_damage_zones` covers all nine `damage_zone_*` columns collectively, and `conf_parts` covers all nine `*_damage_visible` part columns collectively.

The prompt anchors the confidence scale explicitly:

| Range | Meaning |
| :-- | :-- |
| 0.90–1.00 | Directly and unambiguously visible. |
| 0.70–0.89 | Visible but partially occluded, small in frame, or slightly ambiguous. |
| 0.40–0.69 | Weak visual evidence; an informed reading rather than an observation. |
| 0.00–0.39 | Guesswork, or the field was set to an uncertainty label. |

These are **self-reported model confidences**, not calibrated probabilities. Use them for filtering and for benchmarking uncertainty propagation; do not read them as frequentist error rates without validating against the calibration sample.

---

## Validation rules

Rows are never silently dropped. Every rule emits a stable reason code, and failing rows receive a disposition and appear in `data/final/exclusions.csv` or carry flags in `review_reason`.

### Source-table validation rules

**Fatal** (row becomes `excluded_invalid_source`):

| Code | Rule |
| :-- | :-- |
| `claim_id_null` | `claim_id` must be non-null. |
| `claim_id_not_unique` | `claim_id` must be unique. |
| `claim_amount_negative` | `claim_amount` ≥ 0 when present. |
| `vehicle_cost_negative`, `min_coverage_negative`, `max_coverage_negative` | Monetary fields ≥ 0 when present. |
| `max_coverage_lt_min_coverage` | `max_coverage` ≥ `min_coverage` when both present. |
| `policy_expiry_date_unparseable` | `Expiry_date` must parse as a valid date. |
| `claim_amount_conflict` | `Amount` and `claim` disagree materially; no canonical `claim_amount` is created until resolved. |

**Non-fatal flags** (row retained, code added to `review_reason`):

`missing_image`, `image_read_error`, `duplicate_image_reuse`, `duplicate_source_row`, `claim_amount_sentinel_missing`, `missing_financial_fields`, `missing_claim_amount`, `unlabelled_split`

**Informational codes.** `unlabelled_split` records an expected structural property of the test hold-out rather than a defect, so it appears in `review_reason` for audit but does **not** set `needs_manual_review` — otherwise all 600 test rows would demand human attention they do not need. Relatedly, `missing_claim_amount` is raised only on the labelled `train` split, where a null amount is a genuine gap; on the test split a null amount is how the data were published.

### Extraction-output validation rules

**Fatal** (row becomes `excluded_invalid_extraction`):

| Code | Rule |
| :-- | :-- |
| `json_invalid` | Raw model output must parse as JSON. |
| `num_damaged_zones_out_of_range` | Count must be an integer in [0, 9]. |
| `confidence_out_of_range` | Confidences must lie in [0, 1]. |

**Cross-field logic flags:**

| Code | Rule |
| :-- | :-- |
| `zone_count_mismatch` | `num_damaged_zones_visible` disagrees with the count derived from the `damage_zone_*` columns. |
| `damage_absent_but_zones_damaged` | `damage_presence = no` but at least one zone reports damage. |
| `zero_zones_but_damage_present` | `num_damaged_zones_visible = 0` but `damage_presence = yes` (tolerated when `image_quality = poor`). |
| `primary_zone_unknown_with_damage` | `primary_damage_zone = unknown` while damaged zones are counted. |
| `severity_none_but_damage_present` | `damage_severity_visible = none` but `damage_presence = yes`. |
| `damage_absent_but_severity_set` | `damage_presence = no` but severity is `minor`/`moderate`/`severe`. |
| `excess_burned_zones` | More than two zones reported `burned` — fire damage is the level most likely to be over-called. |
| `secondary_zone_equals_primary` | Secondary and primary damage zones are identical. |
| `motorcycle_parts_not_applicable` | Motorcycle part fields coerced to `unclear`. |
| `tow_drivability_contradiction` | Tow not required, yet `drivable_condition = clearly_not_drivable`. |
| `upright_drivability_contradiction` | Vehicle not upright, yet `drivable_condition = clearly_drivable`. |
| `enum_value_coerced` | A categorical value was normalised onto an allowed level. |
| `confidence_missing` | Valid JSON but no overall confidence returned. |
| `moderate_confidence`, `low_confidence` | Confidence banding flags. |

### Merged-table validation rules

- The final table is one row per claim; the join is asserted `one_to_one`.
- Every extracted row must join to exactly one source claim, else the merge raises.
- Every row carries a non-null `inclusion_status`.
- Excluded claim IDs and reasons are written to `data/final/exclusions.csv`.

---

## Release tables

The broad/strict split applies to both the analysis table and the audited table, giving four files (plus `.csv` twins):

| | Broad | Strict |
| :-- | :-- | :-- |
| **Analysis** (43 cols) | `insurance_motor_claims.parquet` | `insurance_motor_claims_strict.parquet` |
| **Audited** (96 cols) | `claims_with_image_features.parquet` | `claims_with_image_features_strict.parquet` |

**Broad release.** All rows with valid source data and a successful extraction, including moderate-confidence and flagged rows. Retains realistic missingness and uncertainty, which is what makes it useful for missingness-sensitive synthetic-data benchmarking.

**Strict release.** Requires *all* of:

- valid source financial fields (`vehicle_cost`, `min_coverage`, `max_coverage`, `policy_expiry_date` all non-null);
- a readable, linked image;
- `json_valid = true`;
- `overall_image_confidence` ≥ 0.80;
- no severe logical contradiction among: `zone_count_mismatch`, `damage_absent_but_zones_damaged`, `zero_zones_but_damage_present`, `severity_none_but_damage_present`, `damage_absent_but_severity_set`, `excess_burned_zones`, `tow_drivability_contradiction`, `upright_drivability_contradiction`.

Both are released because actuarial datasets are small: aggressive filtering to a single table destroys benchmarking value.

Observed row counts, category distributions and reason-code frequencies for the current run are in `data/final/validation_report.json`.

---

## Known limitations

**1. Reused images across claims — material for benchmarking.** 61 distinct photographs are attached to more than one claim row (128 rows in total; groups of 2, 3 and 4, with 20 groups straddling the train/test boundary). The image-derived columns are therefore **not independent across rows**, and any model trained on image features will see train/test leakage if the split is used as published. Filter on `duplicate_image_reuse`, or group-split on `image_sha256`, before evaluating.

**2. The image-derived fields are model output, not ground truth.** They have not been validated against human coding at scale. The calibration workflow (`python -m ffi_pipeline.cli calibrate`) emits a stratified 100-claim review set and contact sheet for exactly this purpose.

In a small visual spot-check, the damage fields tracked the photographs well, but `vehicle_colour` was misread on a severely wrecked vehicle (a dark grey car coded `white`). Colour accuracy plausibly degrades exactly where damage and debris are worst, so treat `vehicle_colour` as the least reliable column on high-severity rows, and verify it against the calibration sample before using it as a covariate.

**3. Photographs are small and heterogeneous.** Typical dimensions are around 275×183 px, and many appear to be stock or web-sourced images rather than adjuster photographs. Fine detail — hairline scratches, small fluid leaks, airbag state — is often simply not resolvable, which is why uncertainty labels are common and legitimate.

**4. `unknown` on zone columns encodes framing, not absence.** See §3.3. Imputing it to `none` will systematically understate damage.

**5. The test split has no targets.** `source_condition` and all claim-amount columns are null for its 600 rows by construction, because the competition never published the hold-out labels.

**6. The images do not always depict damage.** A substantial number show undamaged vehicles, including catalogue-style photographs. This is a property of the original competition data, not an extraction failure.

**7. Currency and units are unspecified.** The competition documented no currency for `vehicle_cost`, `min_coverage`, `max_coverage` or `claim_amount`. Treat them as unitless, and do not benchmark against real-world monetary distributions.
