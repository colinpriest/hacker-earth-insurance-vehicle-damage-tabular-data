"""Stage B: build the canonical one-row-per-claim source table.

Reads `train.csv` and `test.csv`, standardises column names to snake_case,
derives a stable `claim_id`, links each row to exactly one image on disk, and
attaches provenance and integrity metadata. No rows are dropped here: filtering
is the job of the validation layer in Stage D.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pandas as pd

from . import config
from .hashing import inspect_image

# Original competition column -> standardised name. Written out to
# manifests/column_mapping.csv so the rename is auditable.
COLUMN_MAPPING: dict[str, str] = {
    "Image_path": "image_file_name",
    "Insurance_company": "insurance_company",
    "Cost_of_vehicle": "vehicle_cost",
    "Min_coverage": "min_coverage",
    "Max_coverage": "max_coverage",
    "Expiry_date": "policy_expiry_date",
    "Condition": "source_condition",
    "Amount": "claim_amount_raw_amount",
}

# Columns whose presence is checked for the row-level missingness audit.
FINANCIAL_COLUMNS = ["vehicle_cost", "min_coverage", "max_coverage"]

SOURCE_DTYPES = {
    "Image_path": "string",
    "Insurance_company": "string",
    "Cost_of_vehicle": "float64",
    "Min_coverage": "float64",
    "Max_coverage": "float64",
    "Expiry_date": "string",
}


def _read_split(csv_path, split: str) -> pd.DataFrame:
    dtypes = {k: v for k, v in SOURCE_DTYPES.items()}
    df = pd.read_csv(csv_path, dtype=dtypes)
    df["source_split"] = split
    df["source_file_name"] = csv_path.name
    return df


def _load_hash_lookup() -> dict[str, str]:
    if not config.FILE_HASHES_CSV.exists():
        return {}
    hashes = pd.read_csv(config.FILE_HASHES_CSV)
    return dict(zip(hashes["relative_path"], hashes["sha256"]))


def _harmonise_claim_amount(df: pd.DataFrame) -> pd.DataFrame:
    """Derive canonical `claim_amount` from the raw amount columns.

    The released Kaggle data contain only `Amount` (no `claim` column), so the
    precedence rule is trivially "use Amount". The conflict machinery is kept in
    place so that a re-release containing both columns is handled correctly
    rather than silently mis-merged.
    """
    raw_amount = df["claim_amount_raw_amount"]
    raw_claim = df["claim_amount_raw_claim"]

    both_present = raw_amount.notna() & raw_claim.notna()
    conflict = both_present & (raw_amount - raw_claim).abs().gt(0.005).fillna(False)

    sentinel = pd.Series(False, index=df.index)
    if config.TREAT_SENTINELS_AS_MISSING:
        for value in config.NUMERIC_MISSING_SENTINELS:
            sentinel |= raw_amount.eq(value).fillna(False)
            sentinel |= raw_claim.eq(value).fillna(False)

    # Precedence: Amount, then claim. Conflicting rows get no canonical value
    # until the conflict is resolved, per the specification.
    canonical = raw_amount.where(raw_amount.notna(), raw_claim)
    canonical = canonical.mask(conflict)
    canonical = canonical.mask(sentinel)

    df["claim_amount"] = canonical.astype("float64")
    df["claim_amount_conflict"] = conflict.astype(bool)
    df["claim_amount_sentinel"] = sentinel.astype(bool)
    return df


def run() -> pd.DataFrame:
    config.ensure_output_dirs()

    manifest = json.loads(config.ACQUISITION_MANIFEST.read_text(encoding="utf-8"))
    download_ts = pd.Timestamp(manifest["download_timestamp_utc"]).tz_convert("UTC")

    frames = [
        _read_split(config.TRAIN_CSV, "train"),
        _read_split(config.TEST_CSV, "test"),
    ]
    raw = pd.concat(frames, ignore_index=True)

    original_columns = [c for c in raw.columns if c in COLUMN_MAPPING]
    df = raw.rename(columns=COLUMN_MAPPING)

    # Columns documented in the specification but absent from this release are
    # created as all-null so the schema is stable across data revisions.
    for missing in ("source_severity", "claim_amount_raw_claim"):
        if missing not in df.columns:
            df[missing] = pd.NA
    if "claim_amount_raw_amount" not in df.columns:
        df["claim_amount_raw_amount"] = pd.NA
    if "source_condition" not in df.columns:
        df["source_condition"] = pd.NA

    df["claim_amount_raw_amount"] = pd.to_numeric(
        df["claim_amount_raw_amount"], errors="coerce"
    ).astype("float64")
    df["claim_amount_raw_claim"] = pd.to_numeric(
        df["claim_amount_raw_claim"], errors="coerce"
    ).astype("float64")

    # Condition is an unlabelled hold-out for the test split; keep it as a
    # nullable string category rather than an int with a fabricated fill value.
    df["source_condition"] = (
        df["source_condition"]
        .astype("Float64")
        .astype("Int64")
        .astype("string")
    )
    df["source_severity"] = df["source_severity"].astype("string")

    df["policy_expiry_date"] = pd.to_datetime(
        df["policy_expiry_date"], format="%Y-%m-%d", errors="coerce"
    )
    df["policy_expiry_date_parse_error"] = (
        df["policy_expiry_date"].isna() & raw["Expiry_date"].notna().to_numpy()
    )
    df["policy_expiry_date"] = df["policy_expiry_date"].dt.date

    df = _harmonise_claim_amount(df)

    # ---- identifiers -------------------------------------------------------
    df["claim_id"] = (
        df["image_file_name"].astype("string").str.replace(r"\.[^.]+$", "", regex=True)
    )
    if df["claim_id"].isna().any():
        raise ValueError("Encountered rows with no image filename to derive claim_id")

    # ---- image linkage -----------------------------------------------------
    image_dirs = {"train": config.TRAIN_IMAGE_DIR, "test": config.TEST_IMAGE_DIR}
    hash_lookup = _load_hash_lookup()

    image_records = []
    for split, file_name in zip(df["source_split"], df["image_file_name"]):
        path = image_dirs[split] / str(file_name)
        rel = path.relative_to(config.PROJECT_ROOT).as_posix()
        record = inspect_image(path)
        record["image_path"] = rel
        record["image_sha256"] = hash_lookup.get(rel)
        image_records.append(record)

    images = pd.DataFrame(image_records, index=df.index)
    df = pd.concat([df, images], axis=1)

    df["image_available"] = df["image_available"].astype(bool)
    df["image_read_error"] = df["image_read_error"].astype(bool)
    for col in ("image_bytes", "image_width", "image_height"):
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("Int64")

    # ---- duplicate detection ----------------------------------------------
    df["duplicate_claim_id"] = df["claim_id"].duplicated(keep=False)

    value_cols = [c for c in COLUMN_MAPPING.values() if c in df.columns]
    df["duplicate_source_row"] = df.duplicated(subset=value_cols, keep=False)

    hash_counts = df["image_sha256"].value_counts(dropna=True)
    reused = set(hash_counts[hash_counts > 1].index)
    df["duplicate_image_reuse"] = df["image_sha256"].isin(reused) & df[
        "image_sha256"
    ].notna()

    # ---- missingness audit -------------------------------------------------
    audited = [
        "insurance_company",
        "vehicle_cost",
        "min_coverage",
        "max_coverage",
        "policy_expiry_date",
        "claim_amount",
    ]
    missing_matrix = df[audited].isna()
    df["source_missing_fields"] = (
        missing_matrix.apply(
            lambda row: ";".join(sorted(row.index[row])) or pd.NA, axis=1
        ).astype("string")
    )
    df["missing_financial_fields"] = df[FINANCIAL_COLUMNS].isna().any(axis=1)

    # ---- provenance --------------------------------------------------------
    df["source_dataset"] = config.SOURCE_DATASET
    df["source_url"] = config.SOURCE_URL
    df["origin_url"] = config.ORIGIN_URL
    df["source_download_timestamp_utc"] = download_ts
    df["canonical_build_timestamp_utc"] = pd.Timestamp(
        datetime.now(timezone.utc)
    )

    ordered = [
        "claim_id",
        "source_dataset",
        "source_url",
        "origin_url",
        "source_download_timestamp_utc",
        "canonical_build_timestamp_utc",
        "source_file_name",
        "source_split",
        "image_file_name",
        "image_path",
        "image_sha256",
        "image_bytes",
        "image_width",
        "image_height",
        "image_format",
        "image_available",
        "image_read_error",
        "insurance_company",
        "vehicle_cost",
        "min_coverage",
        "max_coverage",
        "policy_expiry_date",
        "policy_expiry_date_parse_error",
        "source_condition",
        "source_severity",
        "claim_amount_raw_amount",
        "claim_amount_raw_claim",
        "claim_amount",
        "claim_amount_conflict",
        "claim_amount_sentinel",
        "duplicate_claim_id",
        "duplicate_source_row",
        "duplicate_image_reuse",
        "source_missing_fields",
        "missing_financial_fields",
    ]
    df = df[ordered].sort_values(["source_split", "claim_id"]).reset_index(drop=True)

    df.to_parquet(config.CANONICAL_CLAIMS, index=False)

    # ---- orphan images -----------------------------------------------------
    linked = set(df["image_path"])
    orphans = []
    for split, directory in image_dirs.items():
        if not directory.exists():
            continue
        for path in sorted(directory.iterdir()):
            if not path.is_file():
                continue
            rel = path.relative_to(config.PROJECT_ROOT).as_posix()
            if rel not in linked:
                orphans.append(
                    {"source_split": split, "image_path": rel, "file_name": path.name}
                )
    pd.DataFrame(
        orphans, columns=["source_split", "image_path", "file_name"]
    ).to_csv(config.ORPHAN_IMAGE_REPORT, index=False)

    # ---- column mapping record --------------------------------------------
    pd.DataFrame(
        [
            {
                "original_column": original,
                "standardised_column": COLUMN_MAPPING[original],
                "present_in_release": original in original_columns,
            }
            for original in COLUMN_MAPPING
        ]
        + [
            {
                "original_column": "Severity",
                "standardised_column": "source_severity",
                "present_in_release": False,
            },
            {
                "original_column": "claim",
                "standardised_column": "claim_amount_raw_claim",
                "present_in_release": False,
            },
        ]
    ).to_csv(config.COLUMN_MAPPING_CSV, index=False)

    print(
        f"[stage B] {len(df)} canonical claims "
        f"({(df['source_split'] == 'train').sum()} train / "
        f"{(df['source_split'] == 'test').sum()} test)\n"
        f"[stage B] images available: {int(df['image_available'].sum())}, "
        f"read errors: {int(df['image_read_error'].sum())}, "
        f"orphans: {len(orphans)}\n"
        f"[stage B] duplicate claim_ids: {int(df['duplicate_claim_id'].sum())}, "
        f"duplicate image hashes: {int(df['duplicate_image_reuse'].sum())}\n"
        f"[stage B] -> {config.CANONICAL_CLAIMS}"
    )
    return df


if __name__ == "__main__":
    run()
