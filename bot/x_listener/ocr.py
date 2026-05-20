import logging
import os
import tempfile
import urllib.request
from functools import lru_cache
from typing import Any

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _get_ocr_engine() -> Any | None:
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception:
        return None

    try:
        return RapidOCR()
    except Exception:
        logger.exception("Failed to initialize RapidOCR engine.")
        return None


def _download_url_to_tempfile(url: str) -> str:
    suffix = os.path.splitext(url.split("?", 1)[0])[1] or ".jpg"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        temp_path = tmp.name

    urllib.request.urlretrieve(url, temp_path)
    return temp_path


def _extract_text_from_ocr_result(result: Any) -> str:
    if not result:
        return ""

    payload = result
    if isinstance(result, tuple) and result:
        payload = result[0]

    lines: list[str] = []
    if isinstance(payload, list):
        for item in payload:
            text = None
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                text = item[1]
            elif isinstance(item, dict):
                text = item.get("text") or item.get("content")
            elif isinstance(item, str):
                text = item

            if text:
                cleaned = str(text).strip()
                if cleaned:
                    lines.append(cleaned)
    elif isinstance(payload, str):
        lines.append(payload.strip())

    return "\n".join(lines).strip()


def extract_text_from_image_url(url: str) -> str:
    engine = _get_ocr_engine()
    if engine is None:
        return ""

    temp_path = ""
    try:
        temp_path = _download_url_to_tempfile(url)
        result = engine(temp_path)
        return _extract_text_from_ocr_result(result)
    except Exception:
        logger.exception("OCR failed for image URL: %s", url)
        return ""
    finally:
        if temp_path:
            try:
                os.unlink(temp_path)
            except OSError:
                logger.exception("Failed cleaning up OCR temp file: %s", temp_path)


def extract_text_from_image_urls(urls: list[str]) -> str:
    lines: list[str] = []
    for url in urls:
        text = extract_text_from_image_url(url)
        if text:
            lines.append(text)
    return "\n".join(lines).strip()
