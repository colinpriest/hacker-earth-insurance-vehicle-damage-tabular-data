# Data Provenance

This document records where every column in `claims_with_image_features` came from, and how the derived columns were produced. Column-level definitions live in [`insurance-motor-claims-data-dictionary.md`](insurance-motor-claims-data-dictionary.md).

## Provenance chain

```
HackerEarth competition            (original publication of the data)
        ↓
Kaggle dataset mirror              (what was actually downloaded)
        ↓
source-data/                       (local raw copy, SHA256-hashed)
        ↓
canonical_claims.parquet           (Stage B: standardised, one row per claim)
        ↓
image_features.parquet             (Stage C: OpenAI vision extraction from the photographs)
        ↓
claims_with_image_features.parquet (Stage D: validated merge)
```

---

## 1. Original source — HackerEarth

The data were first published as the dataset for the HackerEarth Machine Learning Challenge **"Fast, Furious and Insured"**:

- **Competition:** <https://www.hackerearth.com/challenges/competitive/hackerearth-machine-learning-challenge-vehicle-insurance-claim/>

The competition framed a vehicle-insurance scenario: given a photograph submitted with a motor claim plus a small set of policy attributes, predict two targets — `Condition` (whether the vehicle is damaged) and `Amount` (the claim amount). It supplied a labelled training split and an unlabelled hold-out test split; the test-split targets were retained by the organisers for scoring and were never published.

The competition page is the authoritative origin, but it does **not** serve the data files directly to non-participants. The files used here were obtained from the Kaggle mirror described next.

## 2. Actual download source — Kaggle mirror

- **Dataset:** *HackerEarth's Fast, Furious and Insured Challenge*, uploaded by `hotsonhonet`
- **URL:** <https://www.kaggle.com/datasets/hotsonhonet/hackerearths-fast-furious-and-insured-challenge>

This is a third-party mirror of the competition data, not an official HackerEarth release. It is the copy this pipeline ingests. The reproducible acquisition step is:

```bash
kaggle datasets download -d hotsonhonet/hackerearths-fast-furious-and-insured-challenge -p raw_download/
unzip raw_download/hackerearths-fast-furious-and-insured-challenge.zip -d source-data/
```

In this repository the archive had already been downloaded, so Stage A indexes and hashes the unpacked files rather than re-downloading them. `manifests/acquisition_manifest.json` records the dataset URL, the origin competition URL, the acquisition timestamp and its basis, and a per-file SHA256 manifest; `manifests/file_hashes.csv` holds the same checksums in tabular form. Because the zip itself was not retained, `archive_sha256` is null and the per-file checksums are the integrity record.

### What was downloaded

| File / directory | Rows or files | Contents |
| :-- | :-- | :-- |
| `train.csv` | 1,399 rows | Labelled split: policy attributes plus the `Condition` and `Amount` targets. |
| `test.csv` | 600 rows | Unlabelled split: policy attributes only. |
| `trainImages/` | 1,399 images | One JPEG per training claim. |
| `testImages/` | 600 images | One JPEG per test claim. |
| `sample_submission.csv` | 5 rows | Competition submission-format example. Not used by the pipeline. |
| `hackerearths-fast-furious-and-insured-challenge-metadata.json` | — | Kaggle dataset metadata. Not used by the pipeline. |

Total: 2,003 files, ~110 MB. Every image referenced by a CSV exists on disk, and there are no orphan images.

### What was deliberately excluded

The specification excludes derivative material added by later benchmarks built on this competition — in particular the **INSURBIAS** derivative, which adds GPT-4o-generated claim narratives (`narratives.csv`), counterfactual prompt files, and downstream model prediction CSVs. **None of that synthetic text or model output is present here.** Only the original competition tabular files and photographs were ingested.

A second Kaggle mirror of the same competition exists at <https://www.kaggle.com/datasets/infernape/fast-furious-and-insured>. It was **not** used; `hotsonhonet` is the mirror named in the specification and the one recorded in the manifest.

### Licensing and redistribution

The competition data are third-party material redistributed via Kaggle under that platform's terms. This repository therefore **does not redistribute the source data**: `source-data/` and all derived data outputs are excluded by `.gitignore`. To reproduce the dataset, download from the Kaggle URL above under your own account and re-run the pipeline. Check the licence stated on the Kaggle dataset page before redistributing any part of it, including derived tables that embed the original columns.

## 3. Local canonical table (Stage B)

Stage B produces `canonical_claims.parquet` — one row per claim, 1,999 rows — without dropping anything. Transformations applied:

| Step | Detail |
| :-- | :-- |
| Column standardisation | Original names mapped to snake_case; the mapping is written to `manifests/column_mapping.csv`. `Image_path → image_file_name`, `Cost_of_vehicle → vehicle_cost`, `Expiry_date → policy_expiry_date`, `Condition → source_condition`, `Amount → claim_amount_raw_amount`, and so on. |
| Identifier creation | The competition ships no claim key. `claim_id` is derived deterministically from the image filename stem (`img_4513976.jpg` → `img_4513976`). Verified unique across both splits, with no train/test collisions. The original filename is preserved separately in `image_file_name`. |
| Split union | `train.csv` and `test.csv` are concatenated, tagged with `source_split` and `source_file_name`. No row is a join of the two; there is no many-to-many join anywhere in the pipeline. |
| Image linkage | Each row is linked to exactly one file in `trainImages/` or `testImages/` by filename. Every file is opened and verified, recording dimensions, byte size, format, and a read-error flag. |
| Integrity | SHA256 per image, joined from the Stage A manifest. |
| Duplicate detection | Duplicate `claim_id`s, exact duplicate source rows, and repeated image hashes are each flagged rather than removed. |
| Missingness audit | Per-row list of null source columns in `source_missing_fields`, plus a `missing_financial_fields` indicator. |
| Sentinel harmonisation | The single `-999` in `Amount` is treated as a missing-value placeholder: the raw value is preserved, canonical `claim_amount` is nulled, and `claim_amount_sentinel` is set. |
| Provenance stamping | Every row carries `source_dataset`, `source_url`, `origin_url`, `source_download_timestamp_utc` and `source_file_name`. |

Columns named in the specification but **absent from this Kaggle release** — `Severity` and a second `claim` amount column — are created as all-null columns (`source_severity`, `claim_amount_raw_claim`) so that the schema stays stable if a future release contains them.

### Known property of the source data: reused photographs

61 distinct images are attached to more than one claim row, covering 128 rows: 56 images shared by 2 claims, 4 by 3 claims, and 1 by 4 claims. 20 of those groups span the train/test boundary. This is a property of the published competition data, not of this pipeline. Rows are flagged `duplicate_image_reuse` and retained. Anyone modelling the image-derived columns should group-split on `image_sha256`, since the published train/test split leaks across these groups.

## 4. Derivation of the image-derived fields (Stage C)

All 35 structured image columns, their 15 confidence columns, and the extraction audit columns were produced by sending **the photograph alone** to an OpenAI vision model. No tabular field ever entered a prompt. (`num_damaged_zones_derived` is a 36th image-derived column, recomputed from the zone fields during validation rather than requested from the model.)

| Aspect | Detail |
| :-- | :-- |
| Model | `gpt-5.4-mini` (recorded per row in `extraction_model`; configurable via `--model`) |
| API | OpenAI Responses API, one request per claim image |
| Input | Exactly one image per request, base64-encoded as a data URL at `detail: high`, plus the versioned text prompt |
| Output constraint | Strict JSON-schema structured output: every categorical field is an enum, `additionalProperties` is false, and every property is required |
| Prompt | `prompts/image_extraction_v1_0.txt`, version `img_extract_v1_0` (recorded per row in `extraction_prompt_version`) |
| Retries | Up to 4 attempts with exponential backoff on transient errors; the attempt count and last error code are recorded per row |
| Raw audit trail | Every response is appended verbatim to `data/interim/extraction_runs/<run_id>/image_features_raw.jsonl`, alongside a `run_meta.json` capturing the model, prompt version, exact response schema and token totals |

### What the prompt instructs

The full prompt is in `prompts/image_extraction_v1_0.txt`. Its substantive constraints:

- **Observation only.** Use only what is visually observable in the photograph.
- **Explicit prohibitions.** Do not infer or comment on claim amount, repair cost, liability, fault, policy coverage, or the driver's gender or age; do not infer hidden mechanical condition.
- **Declared uncertainty over guessing.** Return the schema's explicit uncertainty label (`unknown`, `unclear`, `not_visible`) when the image cannot support a judgement.
- **Fixed zone geometry.** Nine zones oriented from the vehicle's own perspective, with out-of-frame zones coded `unknown` rather than `none`.
- **Internal consistency.** `num_damaged_zones_visible` must equal the count of zones reported as damaged.
- **Visible proxies flagged as such.** `drivable_condition` and `tow_required_visible_proxy` must rest on visible structural evidence, not on assumptions about repair.
- **Anchored confidence scale.** A four-band rubric mapping evidence strength to a numeric range, with low confidence required where an uncertainty label was returned.

### Determinism and reproducibility

Extraction is **not** bit-for-bit deterministic: the same image may yield slightly different values on re-extraction. Reproducibility is therefore provided by artefact rather than by re-execution — the raw JSONL, the model identifier, the prompt version and the exact response schema are all retained per run. Run directories are keyed on prompt version and model, so re-running resumes rather than duplicating, and a different model or prompt always writes to a new directory. **No previous extraction run is ever overwritten.**

Because 61 photographs appear on more than one claim, the dataset also contains natural repeat measurements: comparing extractions across rows sharing an `image_sha256` gives a free estimate of extraction stability.

## 5. Validation and merge (Stage D)

The canonical table and the extracted features are validated independently, then merged on `claim_id` with a `one_to_one` assertion. Every row is assigned an `inclusion_status`; nothing is silently dropped. Fatal failures are written to `data/final/exclusions.csv` with reason codes, non-fatal issues are recorded in `review_reason`, and aggregate counts land in `data/final/validation_report.json`. Two tables are released — a broad one preserving realistic missingness and a strict high-confidence subset. The rules are enumerated in the [data dictionary](insurance-motor-claims-data-dictionary.md#validation-rules).

## 6. Provenance recorded in the data itself

Every released row carries its own provenance, so the table remains self-describing if separated from this repository:

`source_dataset`, `source_url`, `origin_url`, `source_download_timestamp_utc`, `source_file_name`, `source_split`, `image_file_name`, `image_path`, `image_sha256`, `extraction_model`, `extraction_prompt_version`, `extraction_timestamp_utc`.

## Citation

When using this dataset, cite the original competition and the mirror, and state that the image-derived columns are model-generated:

> Vehicle claim data from the HackerEarth Machine Learning Challenge "Fast, Furious and Insured"
> (<https://www.hackerearth.com/challenges/competitive/hackerearth-machine-learning-challenge-vehicle-insurance-claim/>),
> obtained via the Kaggle mirror `hotsonhonet/hackerearths-fast-furious-and-insured-challenge`
> (<https://www.kaggle.com/datasets/hotsonhonet/hackerearths-fast-furious-and-insured-challenge>).
> Structured image-derived fields were extracted from the accompanying photographs using the
> OpenAI API (model `gpt-5.4-mini`, prompt version `img_extract_v1_0`) and are model-generated
> observations, not adjuster-verified ground truth.
