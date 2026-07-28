"""Calibration sample: a stratified review set for human coding.

The specification recommends manually reviewing ~100 claims, stratified by
apparent damage severity and image quality, before trusting the full extraction,
paying particular attention to the partly-inferential fields
(`drivable_condition`, `tow_required_visible_proxy`).

This module emits a review workbook and an HTML contact sheet so that the sample
can be coded by eye. It is non-blocking: the pipeline does not wait for the
review to be completed.
"""

from __future__ import annotations

import html

import pandas as pd

from . import config

# Fields the reviewer is asked to code independently, chosen because they are the
# most inferential or the most consequential for downstream modelling.
REVIEW_FIELDS = [
    "vehicle_type",
    "vehicle_colour",
    "damage_presence",
    "damage_severity_visible",
    "num_damaged_zones_visible",
    "primary_damage_zone",
    "drivable_condition",
    "tow_required_visible_proxy",
    "photo_viewpoint",
    "image_quality",
]


def build_sample(sample_size: int | None = None, seed: int | None = None) -> pd.DataFrame:
    sample_size = sample_size or config.CALIBRATION_SAMPLE_SIZE
    seed = seed if seed is not None else config.CALIBRATION_RANDOM_SEED

    features = pd.read_parquet(config.FINAL_BROAD)
    eligible = features[features["json_valid"]].copy()
    if eligible.empty:
        raise RuntimeError("No successfully extracted rows available to sample")

    # Stratify by apparent damage severity x image quality, as recommended.
    eligible["_stratum"] = (
        eligible["damage_severity_visible"].astype("string").fillna("unknown")
        + " | "
        + eligible["image_quality"].astype("string").fillna("unknown")
    )

    counts = eligible["_stratum"].value_counts()
    weights = (counts / counts.sum() * sample_size).round().astype(int).clip(lower=1)

    parts = []
    for stratum, take in weights.items():
        group = eligible[eligible["_stratum"] == stratum]
        parts.append(group.sample(n=min(take, len(group)), random_state=seed))
    sample = pd.concat(parts).drop_duplicates("claim_id")

    if len(sample) > sample_size:
        sample = sample.sample(n=sample_size, random_state=seed)
    elif len(sample) < sample_size:
        remainder = eligible[~eligible["claim_id"].isin(sample["claim_id"])]
        top_up = remainder.sample(
            n=min(sample_size - len(sample), len(remainder)), random_state=seed
        )
        sample = pd.concat([sample, top_up])

    return sample.sort_values("_stratum").reset_index(drop=True)


def _contact_sheet(sample: pd.DataFrame) -> str:
    cards = []
    for _, row in sample.iterrows():
        image_rel = (
            config.PROJECT_ROOT / str(row["image_path"])
        ).resolve().as_uri()
        summary = "<br>".join(
            f"<b>{html.escape(field)}</b>: {html.escape(str(row[field]))}"
            for field in REVIEW_FIELDS
        )
        cards.append(
            f"""
    <figure class="card">
      <img src="{image_rel}" alt="{html.escape(str(row['claim_id']))}">
      <figcaption>
        <div class="cid">{html.escape(str(row['claim_id']))}</div>
        <div class="conf">confidence {row['overall_image_confidence']:.2f}
          &middot; {html.escape(str(row['confidence_band']))}</div>
        <div class="fields">{summary}</div>
      </figcaption>
    </figure>"""
        )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Calibration contact sheet ({len(sample)} claims)</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 24px; background: #fafafa; }}
  h1 {{ font-size: 1.25rem; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
           gap: 16px; }}
  .card {{ margin: 0; background: #fff; border: 1px solid #ddd; border-radius: 8px;
           padding: 10px; }}
  .card img {{ width: 100%; height: 190px; object-fit: contain; background: #f0f0f0; }}
  .cid {{ font-weight: 600; margin-top: 6px; }}
  .conf {{ color: #666; font-size: 0.8rem; margin-bottom: 6px; }}
  .fields {{ font-size: 0.78rem; line-height: 1.45; }}
</style>
</head>
<body>
<h1>Calibration contact sheet &mdash; {len(sample)} claims</h1>
<p>Code each image by eye, then compare against
   <code>calibration_sample.csv</code>. Pay particular attention to
   <code>drivable_condition</code> and <code>tow_required_visible_proxy</code>.</p>
<div class="grid">{''.join(cards)}</div>
</body>
</html>
"""


def run(sample_size: int | None = None, seed: int | None = None) -> pd.DataFrame:
    config.ensure_output_dirs()
    sample = build_sample(sample_size, seed)

    columns = [
        "claim_id",
        "source_split",
        "image_path",
        "_stratum",
        "overall_image_confidence",
        "confidence_band",
        "needs_manual_review",
        "review_reason",
        *REVIEW_FIELDS,
    ]
    review = sample[columns].rename(columns={"_stratum": "stratum"})

    # Blank columns for the human coder to fill in, alongside the model's values.
    for field in REVIEW_FIELDS:
        review[f"human_{field}"] = ""
    review["reviewer_notes"] = ""

    out_csv = config.CALIBRATION_DIR / "calibration_sample.csv"
    out_html = config.CALIBRATION_DIR / "calibration_contact_sheet.html"
    review.to_csv(out_csv, index=False)
    out_html.write_text(_contact_sheet(sample), encoding="utf-8")

    print(
        f"[calibration] {len(review)} claims across "
        f"{review['stratum'].nunique()} strata\n"
        f"[calibration] -> {out_csv}\n"
        f"[calibration] -> {out_html}"
    )
    return review


if __name__ == "__main__":
    run()
