# Vehicle Insurance Claims + Image-Derived Structured Features

A reproducible Python pipeline that turns the HackerEarth / Kaggle **"Fast, Furious and Insured"** vehicle-insurance competition data into a single analysis-ready tabular dataset, enriched with **35 structured fields extracted from the accident photographs** via the OpenAI API.

Built for actuarial modelling and synthetic-tabular-data benchmarking, so the design prioritises deterministic ingestion, schema stability, auditable quality checks, and a hard separation between original source columns and model-derived columns.

![End-to-end pipeline: accident photographs and competition CSVs are inventoried, SHA256-hashed and canonicalised into a claims table (Stages A–B); 35 structured fields per image — damage severity, scene cues, airbag deployment, parts affected — are extracted through the OpenAI API (Stage C); results are validated with one-to-one merge assertions and exported as a 43-column analysis table for modelling or a 96-column audited table carrying the full extraction metadata (Stages D–E). 1,999 claims with 35 derived features.](project-infographic.png)

- **Output grain:** one row per claim, 1,999 claims (1,399 labelled train + 600 unlabelled test)
- **Docs:** [data dictionary](docs/insurance-motor-claims-data-dictionary.md) · [data provenance](docs/data-provenance.md)

### Two output tables

| Table | Files | Columns | Use it when |
| :-- | :-- | :-- | :-- |
| **Analysis** *(primary)* | `data/final/insurance_motor_claims{,_strict}.{csv,parquet}` | **43** — 1 id, 5 numeric, 1 date, 36 categorical | You want an ordinary data table. No provenance, no hashes, no confidences, no extraction metadata, no boolean indicator or sentinel-marker columns, no all-null columns. |
| **Audited** | `data/final/claims_with_image_features{,_strict}.{csv,parquet}` | **96** — adds 18 provenance, 14 extraction audit, 15 field-level confidences, plus raw/flag columns | You need to audit provenance, confidence or validation outcomes. |

Both are one row per claim and join on `claim_id`, so nothing is lost by working from the analysis table.

> **The image-derived columns are model-generated observations of photographs, not adjuster-verified ground truth.** Treat them accordingly. See [Caveats](#caveats).

---

## Quickstart

### 1. Prerequisites

```bash
pip install -r requirements.txt
```

### 2. Source data

The pipeline reads the unpacked Kaggle mirror from `source-data/`. This repository does **not** redistribute it — download it yourself:

```bash
kaggle datasets download -d hotsonhonet/hackerearths-fast-furious-and-insured-challenge -p raw_download/
unzip raw_download/hackerearths-fast-furious-and-insured-challenge.zip -d source-data/
```

Expected layout:

```
source-data/
  train.csv          1,399 rows (labelled)
  test.csv             600 rows (unlabelled)
  trainImages/       1,399 JPEGs
  testImages/          600 JPEGs
```

### 3. API key

Create a `.env` file in the project root:

```
OPENAI_API_KEY=sk-...
```

The pipeline reads the key from `.env` (falling back to the environment variable if the file is absent). `.env` is gitignored — never commit it.

### 4. Run

```bash
PYTHONPATH=src python -m ffi_pipeline.cli all
```

Or one stage at a time:

```bash
PYTHONPATH=src python -m ffi_pipeline.cli acquire     # hash raw files, write manifest
PYTHONPATH=src python -m ffi_pipeline.cli canonical   # build canonical claims table
PYTHONPATH=src python -m ffi_pipeline.cli extract     # OpenAI image extraction
PYTHONPATH=src python -m ffi_pipeline.cli merge       # validate, merge, audited release
PYTHONPATH=src python -m ffi_pipeline.cli analysis    # clean 43-column analysis table
PYTHONPATH=src python -m ffi_pipeline.cli calibrate   # stratified human-review sample
```

Cost check before spending anything:

```bash
PYTHONPATH=src python -m ffi_pipeline.cli extract --dry-run
PYTHONPATH=src python -m ffi_pipeline.cli extract --limit 20 --run-label pilot
```

### 5. Use it

```python
import pandas as pd

df = pd.read_parquet("data/final/insurance_motor_claims.parquet")   # 1,999 x 43
df[["vehicle_cost", "condition", "claim_amount",
    "vehicle_type", "damage_severity_visible", "num_damaged_zones"]].head()
```

Parquet preserves the categorical dtypes and their full declared level sets; the `.csv` twin is plain text. Drop `claim_id` before modelling — it is a join key, not a feature.

---

## Pipeline stages

| Stage | Module | Input | Output |
| :-- | :-- | :-- | :-- |
| **A** Acquisition | `stage_a_acquire.py` | `source-data/` | `manifests/acquisition_manifest.json`, `manifests/file_hashes.csv` |
| **B** Canonical table | `stage_b_canonical.py` | raw CSVs + images | `data/interim/canonical_claims.parquet`, `manifests/column_mapping.csv`, orphan-image report |
| **C** Image extraction | `stage_c_extract.py` | canonical image paths | `data/interim/extraction_runs/<run_id>/image_features_raw.jsonl`, `data/interim/image_features.parquet` |
| **D** Validate & merge | `stage_d_merge.py` | canonical + features | `data/final/claims_with_image_features{,_strict}.parquet`, `exclusions.csv`, `validation_report.json`, `*.schema.json` |
| **E** Analysis table | `stage_e_analysis.py` | audited release | `data/final/insurance_motor_claims{,_strict}.{csv,parquet}` |
| — Calibration | `calibration.py` | broad release | `data/interim/calibration/calibration_sample.csv` + HTML contact sheet |

**Stage A** does not re-download: the archive is already present, so it inventories and SHA256-hashes every raw file and records the dataset URL, origin competition URL and acquisition time. The equivalent `kaggle` command is retained in the module docstring and the manifest.

**Stage B** standardises column names to snake_case (mapping written to `manifests/column_mapping.csv`), derives `claim_id` from the image filename stem, links each row to exactly one image, verifies every image opens, and flags duplicates and missingness. Nothing is dropped here.

**Stage C** sends one image per request with a strict JSON schema — every categorical field is an enum, `additionalProperties` is false. Runs are **resumable and never overwritten**: the run directory is keyed on prompt version + model, so re-running skips already-successful claims, and a different model or prompt writes to a fresh directory. Raw responses are appended verbatim to JSONL for audit.

**Stage D** validates source and extraction independently, merges on `claim_id` with a `one_to_one` assertion, assigns every claim an `inclusion_status`, and writes both a broad and a strict release.

**Stage E** projects that audited release down to the analysis table — dropping every provenance, confidence, audit and indicator column, and typing what remains as numeric, date or categorical with its full declared level set. It re-checks every categorical against the declared levels and fails loudly on anything unexpected, so the clean table cannot silently drift from the schema.

---

## Outputs

```
data/
  interim/
    canonical_claims.parquet              one row per claim, all source fields retained
    image_features.parquet                flattened extraction output
    extraction_runs/<run_id>/
      image_features_raw.jsonl            verbatim API responses (audit trail)
      image_features.parquet              this run's features
      run_meta.json                       model, prompt version, response schema, token totals
    calibration/
      calibration_sample.csv              stratified 100-claim review workbook
      calibration_contact_sheet.html      images + extracted values, side by side
  final/
    insurance_motor_claims.csv/.parquet          ANALYSIS table, broad  (43 cols)
    insurance_motor_claims_strict.csv/.parquet   ANALYSIS table, strict (43 cols)
    claims_with_image_features.parquet    AUDITED release, broad (+ .csv twin)
    claims_with_image_features_strict.parquet  AUDITED release, strict (+ .csv twin)
    claims_with_image_features.schema.json     machine-readable schema
    exclusions.csv                        excluded claim IDs + reason codes
    validation_report.json                counts, distributions, reason-code frequencies
    orphan_images.csv                     images not linked to any claim row
manifests/
  acquisition_manifest.json               source URLs, timestamps, per-file SHA256
  file_hashes.csv                         checksums in tabular form
  column_mapping.csv                      original → standardised column names
```

### Broad vs strict

The broad/strict split applies to both tables, giving four files:

| | Contents | Rows |
| :-- | :-- | :-- |
| **Broad** | All rows with valid source data and a successful extraction, including moderate-confidence and flagged rows | 1,999 |
| **Strict** | Valid financials, readable image, valid JSON, `overall_image_confidence ≥ 0.80`, no severe logical contradiction | 979 |

Both are released deliberately: actuarial datasets are small, and filtering to a single aggressive table throws away benchmarking value.

### Reading the analysis table

`unknown`, `unclear` and `not_visible` are **real categorical levels, not missing values** — they are kept rather than nulled because they carry information a null would destroy. In particular, `unknown` on a `damage_zone_*` column means *that zone is not visible in the photograph*, a statement about camera framing rather than about damage. Recoding it to `none` will systematically understate damage. Nulls, by contrast, mean genuinely absent data: the unlabelled test targets, blank source columns, and the one placeholder claim amount.

Ordinal columns (`damage_severity_visible`, `image_quality`, `occlusion_level`, `drivable_condition`) are stored **unordered**, because each carries an uncertainty label with no place on its scale. The intended orders are in the [data dictionary](docs/insurance-motor-claims-data-dictionary.md) and in `ORDINAL_ORDERS` in `src/ffi_pipeline/schema.py`.

---

## Columns

### From the original competition data (7)

`insurance_company` (11 anonymised codes) · `vehicle_cost` · `min_coverage` · `max_coverage` · `policy_expiry_date` · `condition` (target 1, `0`/`1`) · `claim_amount` (target 2)

### Derived from the photographs (35)

All enum-constrained apart from the zone count (full definitions and every level in the [data dictionary](docs/insurance-motor-claims-data-dictionary.md)):

- **Vehicle** — `vehicle_type`, `vehicle_colour`, `drivable_condition`
- **Damage summary** — `damage_presence`, `damage_severity_visible`, `num_damaged_zones`, `primary_damage_zone`, `secondary_damage_zone`, `damage_pattern`
- **Nine zones** — `damage_zone_{left,front_left,front,front_right,right,rear_right,rear,rear_left,top}`, each `none`/`scratched`/`dented`/`burned`/`multiple`/`unknown`
- **Nine parts** — `{bumper,headlight,windshield,window,wheel,door,hood,trunk_tailgate,roof}_damage_visible`, each `yes`/`no`/`unclear`
- **Scene cues** — `airbag_deployed_visible`, `fluid_leak_visible`, `vehicle_upright`, `tow_required_visible_proxy`, `photo_viewpoint`, `image_quality`, `occlusion_level`, `lighting_condition`

Plus `claim_id`, giving the 43 columns of the analysis table.

The audited table adds, on top of these: `overall_image_confidence` and 15 `conf_*` field-level scores, the extraction metadata, the validation flags, and the provenance and image-integrity columns.

The prompt ([`prompts/image_extraction_v1_0.txt`](prompts/image_extraction_v1_0.txt)) restricts the model to visual observation and explicitly forbids inferring claim amount, liability, coverage or driver characteristics. **No tabular field is ever sent to the API** — the model sees the photograph and nothing else.

---

## Configuration

Everything lives in [`src/ffi_pipeline/config.py`](src/ffi_pipeline/config.py). The knobs most likely to matter:

| Setting | Default | Meaning |
| :-- | :-- | :-- |
| `DEFAULT_MODEL` | `gpt-5.4-mini` | Extraction model (`--model`) |
| `DEFAULT_EXTRACTION_SCOPE` | `all` | `all`, `train` or `test` (`--scope`) |
| `DEFAULT_MAX_WORKERS` | `8` | Concurrent API requests (`--max-workers`) |
| `DEFAULT_MAX_ATTEMPTS` | `4` | Retries per image on transient errors |
| `PROMPT_VERSION` | `img_extract_v1_0` | Versioned prompt identifier, stamped on every row |
| `TREAT_SENTINELS_AS_MISSING` | `True` | Treat `-999` in `Amount` as missing rather than as a value |
| `CONFIDENCE_ACCEPT` / `CONFIDENCE_FLAG` | `0.80` / `0.60` | Confidence bands for accept / flag / re-extract |
| `MAX_BURNED_ZONES_BEFORE_REVIEW` | `2` | Flag threshold for over-called fire damage |

### Decisions taken where the spec left a choice

| Decision | Chosen | Why |
| :-- | :-- | :-- |
| Extraction scope | All 1,999 claims (train + test) | Maximises dataset size; test rows simply have null targets, and carry `source_split` in the audited table |
| Model | `gpt-5.4-mini` | Good vision quality with structured outputs at low cost, well matched to these small images |
| `-999` in `Amount` | Nulled + flagged | It is a missing-data placeholder on a single row, not a negative claim; the raw value is preserved in `claim_amount_raw_amount` |
| Calibration review | Sample generated, pipeline not blocked | Emits the review workbook and contact sheet without gating the full run on human coding |

Each is a one-line change in `config.py` or a CLI flag.

---

## Reference run

The committed documentation describes this run (`gpt-5.4-mini`, prompt `img_extract_v1_0`, all 1,999 claims):

| Metric | Value |
| :-- | :-- |
| Images extracted | 1,999 / 1,999 — **zero API failures, zero retries** |
| Valid JSON responses | 1,999 (100%) |
| Tokens (in / out) | 4,365,688 / 1,230,024 |
| Broad release rows | 1,999 (887 `included`, 1,112 `included_flagged`) |
| Strict release rows | 979 |
| Excluded rows | 0 |
| Analysis table | 1,999 × 43 broad · 979 × 43 strict |
| `overall_image_confidence` | mean 0.72, median 0.82, range 0.02–0.97 |
| Confidence bands | 1,118 high · 376 moderate · 505 low |

Most frequent review flags: `unlabelled_split` (600, informational), `low_confidence` (505), `moderate_confidence` (376), `duplicate_image_reuse` (128), `zone_count_mismatch` (110), `missing_financial_fields` (89), `zero_zones_but_damage_present` (21), `motorcycle_parts_not_applicable` (18), `excess_burned_zones` (13).

Both tables were independently re-checked against the declared schema. The audited table: column names and order, non-nullable columns, every categorical level, the [0, 9] zone-count range, all confidences in [0, 1], `claim_amount ≥ 0`, `max_coverage ≥ min_coverage`, flag/status consistency. The analysis table: column order, no boolean/all-null/audit columns surviving, every column numeric, date or categorical, every categorical value inside its declared level set, and values reconciling row-for-row with the audited table. All checks pass.

The only nulls in the analysis table are the legitimate ones: 89 rows missing source financials, 600 unlabelled test `condition`, and 612 `claim_amount` (600 test + 11 published blank + 1 placeholder).

## Caveats

**Reused photographs — read this before modelling.** 61 distinct images are attached to more than one claim row (128 rows; groups of 2, 3 and 4, with 20 groups spanning the train/test boundary). This is a property of the published competition data. The image-derived columns are therefore **not independent across rows**, and the published train/test split leaks.

The columns you need to act on this — `image_sha256` and `duplicate_image_reuse` — live in the audited table, not the analysis table. Join them across on `claim_id`:

```python
import pandas as pd

df    = pd.read_parquet("data/final/insurance_motor_claims.parquet")
audit = pd.read_parquet("data/final/claims_with_image_features.parquet")

df = df.merge(audit[["claim_id", "image_sha256", "duplicate_image_reuse"]], on="claim_id")
clean = df[~df.duplicate_image_reuse]        # or group-split on image_sha256
```

**Model output, not ground truth.** The image-derived fields have not been validated against human coding at scale. Run `calibrate` and code the sample before treating them as labels. `drivable_condition` and `tow_required_visible_proxy` are the most inferential and warrant the most scrutiny.

In a small visual spot-check, damage fields (severity, zones, drivability, viewpoint) matched the photographs well, including edge cases the uncertainty labels handled correctly. `vehicle_colour` was the one field observed to fail: on a severely wrecked, debris-strewn vehicle a dark grey car was coded `white`. Expect colour accuracy to degrade precisely where damage is worst — treat `vehicle_colour` as the least reliable field on high-severity rows.

**Extraction is not bit-reproducible.** The same image can yield slightly different values on re-extraction. Reproducibility comes from retained artefacts — raw JSONL, model ID, prompt version, response schema — not from re-execution.

**`unknown` on zone columns means "not visible in frame", not "undamaged".** Imputing it to `none` will systematically understate damage.

**Small, heterogeneous images.** Typically ~275×183 px, many apparently stock or web-sourced rather than adjuster photographs. Fine detail often is not resolvable, so uncertainty labels are common and legitimate. Many images show undamaged vehicles — a property of the original data, not an extraction failure.

**No currency or units** are documented for any monetary field. Treat them as unitless.

**Test split has no targets** by construction: `condition` and `claim_amount` are null for its 600 rows, because the competition never published the hold-out labels. The analysis table carries no split indicator — a null `condition` *is* the test split. If you want it explicitly, join `source_split` from the audited table.

---

## Data licensing

The competition data are third-party material redistributed via Kaggle. **This repository does not redistribute them.** `source-data/` and all derived data outputs (`data/`) are gitignored, because the derived tables embed the original competition columns.

To reproduce: download from the [Kaggle dataset page](https://www.kaggle.com/datasets/hotsonhonet/hackerearths-fast-furious-and-insured-challenge) under your own account, then run the pipeline. Check the licence stated there before redistributing any part of it, derived tables included.

Original competition: [HackerEarth ML Challenge — Vehicle Insurance Claim](https://www.hackerearth.com/challenges/competitive/hackerearth-machine-learning-challenge-vehicle-insurance-claim/). Full chain in [docs/data-provenance.md](docs/data-provenance.md).

Material added by later derivative benchmarks (INSURBIAS synthetic narratives, counterfactual prompts, model predictions) is deliberately **excluded** — only the original competition tables and photographs are ingested.

---

## Repository layout

```
├── src/ffi_pipeline/          pipeline package
│   ├── config.py              paths, provenance constants, runtime knobs
│   ├── schema.py              enums, OpenAI response schema, output table schema
│   ├── validation.py          source / extraction / merge validation rules
│   ├── stage_a_acquire.py     Stage A
│   ├── stage_b_canonical.py   Stage B
│   ├── stage_c_extract.py     Stage C
│   ├── stage_d_merge.py       Stage D
│   ├── stage_e_analysis.py    Stage E
│   ├── calibration.py         stratified human-review sample
│   └── cli.py                 command-line entry point
├── prompts/
│   └── image_extraction_v1_0.txt
├── docs/
│   ├── insurance-motor-claims-data-dictionary.md
│   └── data-provenance.md
├── specs/                     original specification
├── source-data/               raw Kaggle data (gitignored)
├── data/                      pipeline outputs (gitignored)
├── manifests/                 acquisition manifest, hashes, column mapping (gitignored)
├── project-infographic.png    pipeline overview shown above
├── requirements.txt
├── .gitignore
├── .env.example               template — copy to .env and add your key
└── .env                       OPENAI_API_KEY (gitignored)
```

`.gitignore` blocks all image formats so that no source photograph can be committed; `project-infographic.png` is un-ignored by an explicit single-filename exception.
