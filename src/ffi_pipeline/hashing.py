"""File hashing and image inspection helpers."""

from __future__ import annotations

import hashlib
from pathlib import Path

from PIL import Image

_CHUNK = 1024 * 1024


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_image(path: Path) -> dict[str, object]:
    """Return size/dimensions for an image, flagging undecodable files.

    `Image.verify()` catches truncated or corrupt files that `open()` alone
    would accept lazily.
    """
    result: dict[str, object] = {
        "image_bytes": None,
        "image_width": None,
        "image_height": None,
        "image_format": None,
        "image_available": False,
        "image_read_error": False,
    }
    if not path.exists():
        return result

    result["image_bytes"] = path.stat().st_size
    try:
        with Image.open(path) as img:
            result["image_width"], result["image_height"] = img.size
            result["image_format"] = img.format
        with Image.open(path) as img:
            img.verify()
    except Exception:
        result["image_read_error"] = True
        return result

    result["image_available"] = True
    return result
