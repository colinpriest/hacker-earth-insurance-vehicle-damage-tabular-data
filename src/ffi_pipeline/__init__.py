"""Fast, Furious and Insured: claims + image-derived feature pipeline.

Stages:
    A  stage_a_acquire   index and hash the raw Kaggle data, write the manifest
    B  stage_b_canonical build the canonical one-row-per-claim source table
    C  stage_c_extract   extract structured image features via the OpenAI API
    D  stage_d_merge     validate, merge, and write the audited release tables
    E  stage_e_analysis  project down to the clean analysis table
"""

__version__ = "1.0.0"
