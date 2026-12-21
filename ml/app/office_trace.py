"""Optional local experiment artifacts; prediction inputs and outputs are unchanged."""

import hashlib
import json
import logging
import os
from pathlib import Path
from uuid import UUID, uuid4


logger = logging.getLogger(__name__)


def directory():
    value = os.getenv("STYLELINK_OFFICE_ML_TRACE_DIR")
    return Path(value) if value else None


def write_rankings(generation_id, data):
    root = directory()
    if root is None:
        return
    try:
        target = root / f"{UUID(str(generation_id))}.json"
        root.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    except (OSError, ValueError):
        logger.warning("office_ml_trace_write_failed generation_id=%s", generation_id)


def archive_image(url, data):
    root = directory()
    if root is None:
        return
    try:
        digest = hashlib.sha256(data).hexdigest()
        url_hash = hashlib.sha256(url.encode()).hexdigest()
        target = root / "images" / url_hash / f"{digest}.image"
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(f".{uuid4().hex}.tmp")
        temporary.write_bytes(data)
        temporary.replace(target)
    except OSError:
        logger.warning("office_ml_image_archive_failed")
