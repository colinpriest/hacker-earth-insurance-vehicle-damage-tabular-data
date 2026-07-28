"""Stage A: index, hash and manifest the raw competition data.

The specification's Stage A downloads the Kaggle archive with the Kaggle CLI. In
this project the archive has already been downloaded and unpacked into
`source-data/`, so this stage performs the remaining, and reproducibility-
critical, half of the job: it inventories every raw file, computes SHA256
checksums, and writes an acquisition manifest recording where the data came from.

The equivalent download step, retained here for reproducibility, is:

    kaggle datasets download -d hotsonhonet/hackerearths-fast-furious-and-insured-challenge -p raw_download/
    unzip raw_download/hackerearths-fast-furious-and-insured-challenge.zip -d source-data/
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import config
from .hashing import sha256_file

KAGGLE_DOWNLOAD_COMMAND = (
    "kaggle datasets download -d "
    "hotsonhonet/hackerearths-fast-furious-and-insured-challenge -p raw_download/"
)


def _iter_raw_files() -> list[Path]:
    return sorted(p for p in config.RAW_DIR.rglob("*") if p.is_file())


def _acquisition_timestamp(files: list[Path]) -> datetime:
    """Best available acquisition time for pre-downloaded data.

    An explicit SOURCE_DOWNLOAD_TIMESTAMP_UTC environment variable wins; failing
    that, the earliest modification time across the raw files is used, since
    unpacking an archive stamps all files at download time.
    """
    override = os.environ.get("SOURCE_DOWNLOAD_TIMESTAMP_UTC", "").strip()
    if override:
        return datetime.fromisoformat(override.replace("Z", "+00:00")).astimezone(
            timezone.utc
        )
    if not files:
        return datetime.now(timezone.utc)
    earliest = min(p.stat().st_mtime for p in files)
    return datetime.fromtimestamp(earliest, tz=timezone.utc)


def run() -> dict:
    config.ensure_output_dirs()

    if not config.RAW_DIR.exists():
        raise FileNotFoundError(
            f"Raw data directory not found: {config.RAW_DIR}\n"
            f"Download it with:\n    {KAGGLE_DOWNLOAD_COMMAND}"
        )

    files = _iter_raw_files()
    if not files:
        raise FileNotFoundError(f"No files found under {config.RAW_DIR}")

    rows = []
    for path in files:
        rel = path.relative_to(config.PROJECT_ROOT).as_posix()
        rows.append(
            {
                "relative_path": rel,
                "file_name": path.name,
                "parent": path.parent.relative_to(config.RAW_DIR).as_posix() or ".",
                "size_bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
        )

    hashes = pd.DataFrame(rows)
    hashes.to_csv(config.FILE_HASHES_CSV, index=False)

    download_ts = _acquisition_timestamp(files)
    by_parent = (
        hashes.groupby("parent")
        .agg(file_count=("file_name", "size"), total_bytes=("size_bytes", "sum"))
        .reset_index()
        .to_dict(orient="records")
    )

    manifest = {
        "source_dataset_name": config.SOURCE_DATASET_NAME,
        "source_dataset": config.SOURCE_DATASET,
        "source_platform": config.SOURCE_PLATFORM,
        "source_origin": config.SOURCE_ORIGIN,
        "source_url": config.SOURCE_URL,
        "origin_url": config.ORIGIN_URL,
        "download_timestamp_utc": download_ts.isoformat(),
        "download_timestamp_basis": (
            "SOURCE_DOWNLOAD_TIMESTAMP_UTC environment override"
            if os.environ.get("SOURCE_DOWNLOAD_TIMESTAMP_UTC")
            else "earliest mtime of unpacked raw files"
        ),
        "acquisition_method": (
            "Pre-downloaded Kaggle archive unpacked into source-data/. The "
            "archive itself is not retained locally, so archive_sha256 is null; "
            "per-file SHA256 checksums below provide the integrity record."
        ),
        "equivalent_download_command": KAGGLE_DOWNLOAD_COMMAND,
        "archive_sha256": None,
        "manifest_generated_utc": datetime.now(timezone.utc).isoformat(),
        "raw_root": config.RAW_DIR.relative_to(config.PROJECT_ROOT).as_posix(),
        "file_count": int(len(hashes)),
        "total_bytes": int(hashes["size_bytes"].sum()),
        "directory_summary": by_parent,
        "file_manifest": rows,
    }
    config.ACQUISITION_MANIFEST.write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )

    print(
        f"[stage A] {len(rows)} raw files hashed "
        f"({manifest['total_bytes'] / 1e6:.1f} MB)\n"
        f"[stage A] manifest -> {config.ACQUISITION_MANIFEST}\n"
        f"[stage A] hashes   -> {config.FILE_HASHES_CSV}"
    )
    return manifest


if __name__ == "__main__":
    run()
