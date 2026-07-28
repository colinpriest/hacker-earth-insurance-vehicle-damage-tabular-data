"""Central configuration for the Fast, Furious and Insured ingestion pipeline.

Every path is derived from the project root so the pipeline can be run from any
working directory. Runtime knobs that a user is likely to change (model, scope,
concurrency) are exposed as module-level constants and as CLI flags.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# The Kaggle archive has already been downloaded and unpacked here, so Stage A
# indexes and hashes this directory instead of calling the Kaggle API.
RAW_DIR = PROJECT_ROOT / "source-data"
TRAIN_CSV = RAW_DIR / "train.csv"
TEST_CSV = RAW_DIR / "test.csv"
TRAIN_IMAGE_DIR = RAW_DIR / "trainImages"
TEST_IMAGE_DIR = RAW_DIR / "testImages"

DATA_DIR = PROJECT_ROOT / "data"
INTERIM_DIR = DATA_DIR / "interim"
FINAL_DIR = DATA_DIR / "final"
EXTRACTION_RUNS_DIR = INTERIM_DIR / "extraction_runs"

MANIFEST_DIR = PROJECT_ROOT / "manifests"
ACQUISITION_MANIFEST = MANIFEST_DIR / "acquisition_manifest.json"
FILE_HASHES_CSV = MANIFEST_DIR / "file_hashes.csv"
COLUMN_MAPPING_CSV = MANIFEST_DIR / "column_mapping.csv"

PROMPT_DIR = PROJECT_ROOT / "prompts"
DOCS_DIR = PROJECT_ROOT / "docs"

CANONICAL_CLAIMS = INTERIM_DIR / "canonical_claims.parquet"
IMAGE_FEATURES = INTERIM_DIR / "image_features.parquet"

FINAL_BROAD = FINAL_DIR / "claims_with_image_features.parquet"
FINAL_STRICT = FINAL_DIR / "claims_with_image_features_strict.parquet"
FINAL_SCHEMA_JSON = FINAL_DIR / "claims_with_image_features.schema.json"
EXCLUSIONS_CSV = FINAL_DIR / "exclusions.csv"
VALIDATION_REPORT = FINAL_DIR / "validation_report.json"
ORPHAN_IMAGE_REPORT = FINAL_DIR / "orphan_images.csv"

CALIBRATION_DIR = INTERIM_DIR / "calibration"

ALL_OUTPUT_DIRS = (
    INTERIM_DIR,
    FINAL_DIR,
    EXTRACTION_RUNS_DIR,
    MANIFEST_DIR,
    CALIBRATION_DIR,
)

# --------------------------------------------------------------------------- #
# Provenance constants (recorded on every canonical row)
# --------------------------------------------------------------------------- #

SOURCE_DATASET = "kaggle_fast_furious_insured"
SOURCE_DATASET_NAME = "hackerearths-fast-furious-and-insured-challenge"
SOURCE_PLATFORM = "kaggle"
SOURCE_ORIGIN = "HackerEarth competition mirror"
SOURCE_URL = (
    "https://www.kaggle.com/datasets/hotsonhonet/"
    "hackerearths-fast-furious-and-insured-challenge"
)
ORIGIN_URL = (
    "https://www.hackerearth.com/challenges/competitive/"
    "hackerearth-machine-learning-challenge-vehicle-insurance-claim/"
)

# --------------------------------------------------------------------------- #
# Extraction defaults
# --------------------------------------------------------------------------- #

PROMPT_VERSION = "img_extract_v1_0"
PROMPT_FILE = PROMPT_DIR / f"image_extraction_v1_0.txt"

DEFAULT_MODEL = "gpt-5.4-mini"
DEFAULT_REASONING_EFFORT = "low"
DEFAULT_IMAGE_DETAIL = "high"
DEFAULT_MAX_WORKERS = 8
DEFAULT_MAX_ATTEMPTS = 4
DEFAULT_RETRY_BASE_SECONDS = 2.0

# Scope of the extraction job: "all" (train + test), "train", or "test".
DEFAULT_EXTRACTION_SCOPE = "all"

# --------------------------------------------------------------------------- #
# Data-cleaning policy
# --------------------------------------------------------------------------- #

# Values that the competition organisers used as "missing" placeholders in
# otherwise-numeric columns. Exactly one such value occurs in the released data
# (Amount == -999 on a single train row, whose Condition is 1). It is nulled out
# in the canonical claim_amount and flagged, while the raw value is preserved.
NUMERIC_MISSING_SENTINELS = (-999.0,)
TREAT_SENTINELS_AS_MISSING = True

# Confidence thresholds from the specification.
CONFIDENCE_ACCEPT = 0.80
CONFIDENCE_FLAG = 0.60

# More than this many zones reported as "burned" triggers manual review, because
# fire damage is the enum value a vision model is most likely to over-call.
MAX_BURNED_ZONES_BEFORE_REVIEW = 2

CALIBRATION_SAMPLE_SIZE = 100
CALIBRATION_RANDOM_SEED = 20260728


@dataclass
class ExtractionConfig:
    """Runtime settings for a single Stage C extraction run."""

    model: str = DEFAULT_MODEL
    prompt_version: str = PROMPT_VERSION
    reasoning_effort: str = DEFAULT_REASONING_EFFORT
    image_detail: str = DEFAULT_IMAGE_DETAIL
    max_workers: int = DEFAULT_MAX_WORKERS
    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    retry_base_seconds: float = DEFAULT_RETRY_BASE_SECONDS
    scope: str = DEFAULT_EXTRACTION_SCOPE
    limit: int | None = None
    claim_ids: tuple[str, ...] = field(default_factory=tuple)
    run_label: str | None = None

    @property
    def run_id(self) -> str:
        """Directory name for this run.

        Runs are keyed on prompt version + model (+ optional label) so that a
        re-run with identical settings resumes rather than duplicating work,
        while a different model or prompt always writes to a fresh directory.
        Prior runs are never overwritten.
        """
        base = f"{self.prompt_version}__{self.model.replace('/', '_')}"
        return f"{base}__{self.run_label}" if self.run_label else base

    @property
    def run_dir(self) -> Path:
        return EXTRACTION_RUNS_DIR / self.run_id

    @property
    def raw_jsonl(self) -> Path:
        return self.run_dir / "image_features_raw.jsonl"

    @property
    def run_meta(self) -> Path:
        return self.run_dir / "run_meta.json"

    @property
    def run_parquet(self) -> Path:
        return self.run_dir / "image_features.parquet"


def load_openai_api_key(env_path: Path | None = None) -> str:
    """Read OPENAI_API_KEY from the project .env file.

    The .env file is the authoritative source for this project. A pre-existing
    environment variable is used only as a fallback so that CI can inject one.
    """
    env_path = env_path or (PROJECT_ROOT / ".env")
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            if key.strip() == "OPENAI_API_KEY":
                return value.strip().strip('"').strip("'")

    fallback = os.environ.get("OPENAI_API_KEY", "").strip()
    if fallback:
        return fallback

    raise RuntimeError(
        f"OPENAI_API_KEY not found in {env_path} nor in the environment. "
        "Add a line of the form OPENAI_API_KEY=sk-... to the project .env file."
    )


def ensure_output_dirs() -> None:
    for directory in ALL_OUTPUT_DIRS:
        directory.mkdir(parents=True, exist_ok=True)
