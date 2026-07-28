"""Stage C: extract structured image features via the OpenAI API.

One API call per claim image, constrained by the strict JSON schema in
`schema.py`. Raw responses are appended to a versioned JSONL file for
auditability, and the run is resumable: re-running with the same model and
prompt version skips claims that already succeeded, and never overwrites a
previous run's outputs.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from openai import OpenAI

from . import config, schema
from .config import ExtractionConfig

_WRITE_LOCK = threading.Lock()
_PROGRESS_LOCK = threading.Lock()

# Error classes worth retrying; anything else fails fast to avoid burning quota.
_RETRYABLE_MARKERS = (
    "rate_limit",
    "timeout",
    "timed out",
    "overloaded",
    "server_error",
    "service_unavailable",
    "connection",
    "temporarily",
    "502",
    "503",
    "504",
    "529",
)


def _encode_image(path: Path) -> str:
    mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
    payload = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{payload}"


def _error_code(exc: Exception) -> str:
    code = getattr(exc, "code", None)
    if code:
        return str(code)
    status = getattr(exc, "status_code", None)
    if status:
        return f"http_{status}"
    return type(exc).__name__


def _is_retryable(exc: Exception) -> bool:
    blob = f"{_error_code(exc)} {exc}".lower()
    return any(marker in blob for marker in _RETRYABLE_MARKERS)


def _load_completed(jsonl_path: Path) -> set[str]:
    """claim_ids already extracted successfully in this run directory."""
    done: set[str] = set()
    if not jsonl_path.exists():
        return done
    with jsonl_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if record.get("json_valid"):
                done.add(record["claim_id"])
    return done


def _append_record(jsonl_path: Path, record: dict) -> None:
    with _WRITE_LOCK:
        with jsonl_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _extract_one(
    client: OpenAI,
    cfg: ExtractionConfig,
    prompt: str,
    response_schema: dict,
    row: dict,
) -> dict:
    """Call the API for a single claim image, with bounded retries."""
    image_path = config.PROJECT_ROOT / row["image_path"]
    record: dict = {
        "claim_id": row["claim_id"],
        "image_path": row["image_path"],
        "image_sha256": row.get("image_sha256"),
        "source_split": row.get("source_split"),
        "extraction_model": cfg.model,
        "extraction_prompt_version": cfg.prompt_version,
        "extraction_timestamp_utc": None,
        "json_valid": False,
        "api_attempt_count": 0,
        "api_error_code": None,
        "api_input_tokens": None,
        "api_output_tokens": None,
        "raw_response_text": None,
        "parsed": None,
    }

    try:
        data_url = _encode_image(image_path)
    except Exception as exc:
        record["api_error_code"] = f"image_read_error:{type(exc).__name__}"
        record["extraction_timestamp_utc"] = datetime.now(timezone.utc).isoformat()
        return record

    for attempt in range(1, cfg.max_attempts + 1):
        record["api_attempt_count"] = attempt
        try:
            response = client.responses.create(
                model=cfg.model,
                reasoning={"effort": cfg.reasoning_effort},
                input=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "input_text", "text": prompt},
                            {
                                "type": "input_image",
                                "image_url": data_url,
                                "detail": cfg.image_detail,
                            },
                        ],
                    }
                ],
                text={
                    "format": {
                        "type": "json_schema",
                        "name": schema.RESPONSE_SCHEMA_NAME,
                        "strict": True,
                        "schema": response_schema,
                    }
                },
            )
            record["extraction_timestamp_utc"] = datetime.now(timezone.utc).isoformat()
            record["raw_response_text"] = response.output_text
            if response.usage is not None:
                record["api_input_tokens"] = response.usage.input_tokens
                record["api_output_tokens"] = response.usage.output_tokens

            try:
                record["parsed"] = json.loads(response.output_text)
                record["json_valid"] = True
                record["api_error_code"] = None
            except json.JSONDecodeError as exc:
                record["api_error_code"] = f"json_decode_error:{exc.msg}"
                if attempt < cfg.max_attempts:
                    time.sleep(cfg.retry_base_seconds * attempt)
                    continue
            return record

        except Exception as exc:  # noqa: BLE001 - error code is recorded, not swallowed
            record["api_error_code"] = _error_code(exc)
            record["extraction_timestamp_utc"] = datetime.now(timezone.utc).isoformat()
            if attempt < cfg.max_attempts and _is_retryable(exc):
                time.sleep(cfg.retry_base_seconds * (2 ** (attempt - 1)))
                continue
            return record

    return record


def _select_claims(cfg: ExtractionConfig) -> pd.DataFrame:
    claims = pd.read_parquet(config.CANONICAL_CLAIMS)

    if cfg.scope in ("train", "test"):
        claims = claims[claims["source_split"] == cfg.scope]
    elif cfg.scope != "all":
        raise ValueError(f"Unknown extraction scope: {cfg.scope!r}")

    if cfg.claim_ids:
        claims = claims[claims["claim_id"].isin(cfg.claim_ids)]

    # Claims without a readable image are retained in the canonical table but
    # excluded from extraction, per the specification.
    claims = claims[claims["image_available"]]

    claims = claims.sort_values("claim_id")
    if cfg.limit is not None:
        claims = claims.head(cfg.limit)
    return claims


def flatten_records(records: list[dict]) -> pd.DataFrame:
    """Flatten raw JSONL records into the tabular image-features frame."""
    rows = []
    for record in records:
        parsed = record.get("parsed") or {}
        observations = parsed.get("observations") or {}
        confidences = parsed.get("confidences") or {}

        row: dict = {
            "claim_id": record["claim_id"],
            "extraction_model": record.get("extraction_model"),
            "extraction_prompt_version": record.get("extraction_prompt_version"),
            "extraction_timestamp_utc": record.get("extraction_timestamp_utc"),
            "json_valid": bool(record.get("json_valid")),
            "api_attempt_count": record.get("api_attempt_count") or 0,
            "api_error_code": record.get("api_error_code"),
            "api_input_tokens": record.get("api_input_tokens"),
            "api_output_tokens": record.get("api_output_tokens"),
            "overall_image_confidence": parsed.get("overall_image_confidence"),
        }
        for name in schema.EXTRACTED_FIELD_NAMES:
            row[name] = observations.get(name)
        for name in schema.CONFIDENCE_FIELDS:
            row[f"conf_{name}"] = confidences.get(name)
        rows.append(row)

    df = pd.DataFrame(rows)
    if df.empty:
        return df

    # Keep the most recent successful attempt per claim.
    df["_ts"] = pd.to_datetime(df["extraction_timestamp_utc"], errors="coerce", utc=True)
    df = df.sort_values(["json_valid", "_ts"]).drop_duplicates("claim_id", keep="last")
    df = df.drop(columns="_ts")

    df["extraction_timestamp_utc"] = pd.to_datetime(
        df["extraction_timestamp_utc"], errors="coerce", utc=True
    )
    df["num_damaged_zones_visible"] = pd.to_numeric(
        df["num_damaged_zones_visible"], errors="coerce"
    ).astype("Int64")
    for col in ("api_attempt_count", "api_input_tokens", "api_output_tokens"):
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("Int64")
    df["overall_image_confidence"] = pd.to_numeric(
        df["overall_image_confidence"], errors="coerce"
    ).astype("float64")
    for name in schema.CONFIDENCE_FIELDS:
        df[f"conf_{name}"] = pd.to_numeric(
            df[f"conf_{name}"], errors="coerce"
        ).astype("float64")

    return df.sort_values("claim_id").reset_index(drop=True)


def _read_all_records(jsonl_path: Path) -> list[dict]:
    records = []
    if not jsonl_path.exists():
        return records
    with jsonl_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return records


def run(cfg: ExtractionConfig | None = None, dry_run: bool = False) -> pd.DataFrame:
    cfg = cfg or ExtractionConfig()
    config.ensure_output_dirs()
    cfg.run_dir.mkdir(parents=True, exist_ok=True)

    prompt = config.PROMPT_FILE.read_text(encoding="utf-8")
    response_schema = schema.build_response_schema()

    claims = _select_claims(cfg)
    completed = _load_completed(cfg.raw_jsonl)
    pending = claims[~claims["claim_id"].isin(completed)]

    print(
        f"[stage C] run_id={cfg.run_id}\n"
        f"[stage C] model={cfg.model} scope={cfg.scope} "
        f"candidates={len(claims)} already_done={len(completed & set(claims['claim_id']))} "
        f"pending={len(pending)}"
    )

    if dry_run:
        print("[stage C] dry run: no API calls made")
        return pd.DataFrame()

    if not pending.empty:
        client = OpenAI(api_key=config.load_openai_api_key())
        rows = pending.to_dict(orient="records")
        total = len(rows)
        done = 0
        failures = 0
        started = time.time()

        with ThreadPoolExecutor(max_workers=cfg.max_workers) as pool:
            futures = {
                pool.submit(
                    _extract_one, client, cfg, prompt, response_schema, row
                ): row["claim_id"]
                for row in rows
            }
            for future in as_completed(futures):
                record = future.result()
                _append_record(cfg.raw_jsonl, record)
                with _PROGRESS_LOCK:
                    done += 1
                    if not record["json_valid"]:
                        failures += 1
                    if done % 25 == 0 or done == total:
                        rate = done / max(time.time() - started, 1e-6)
                        print(
                            f"[stage C] {done}/{total} "
                            f"({failures} failed) {rate:.1f}/s",
                            flush=True,
                        )

    records = _read_all_records(cfg.raw_jsonl)
    features = flatten_records(records)

    if not features.empty:
        features.to_parquet(cfg.run_parquet, index=False)
        features.to_parquet(config.IMAGE_FEATURES, index=False)

    meta = {
        "run_id": cfg.run_id,
        "model": cfg.model,
        "prompt_version": cfg.prompt_version,
        "prompt_file": config.PROMPT_FILE.relative_to(config.PROJECT_ROOT).as_posix(),
        "reasoning_effort": cfg.reasoning_effort,
        "image_detail": cfg.image_detail,
        "scope": cfg.scope,
        "response_schema": response_schema,
        "records_total": int(len(features)),
        "records_json_valid": int(features["json_valid"].sum()) if not features.empty else 0,
        "input_tokens_total": int(features["api_input_tokens"].sum(skipna=True))
        if not features.empty
        else 0,
        "output_tokens_total": int(features["api_output_tokens"].sum(skipna=True))
        if not features.empty
        else 0,
        "last_updated_utc": datetime.now(timezone.utc).isoformat(),
    }
    cfg.run_meta.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    print(
        f"[stage C] extracted {meta['records_json_valid']}/{meta['records_total']} "
        f"valid records\n"
        f"[stage C] tokens in/out: {meta['input_tokens_total']}/"
        f"{meta['output_tokens_total']}\n"
        f"[stage C] raw -> {cfg.raw_jsonl}\n"
        f"[stage C] features -> {config.IMAGE_FEATURES}"
    )
    return features


if __name__ == "__main__":
    run()
