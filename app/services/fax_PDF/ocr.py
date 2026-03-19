# app/services/fax_PDF/ocr.py
from __future__ import annotations

import os
import time
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple, Any, Literal, TypedDict

from ...core.config import settings  # your project settings

# LLMWhisperer v2 client (per official docs)
from unstract.llmwhisperer import LLMWhispererClientV2
from unstract.llmwhisperer.client_v2 import LLMWhispererClientException

log = logging.getLogger(__name__)


# ---------- Public types ----------

class OCRMeta(TypedDict, total=False):
    engine: Literal["LLMWhispererV2"]
    whisper_hash: str
    status_code: int
    pages_to_extract: str
    add_line_nos: bool
    page_separator: str
    wait_for_completion: bool
    wait_timeout: int
    base_url: str


@dataclass(frozen=True)
class HighlightRect:
    page: int
    x1: float
    y1: float
    x2: float
    y2: float


# ---------- Internal helpers ----------

def _resolve_api_key() -> str:
    """
    Reads API key from settings first, then env.
    Env var name follows LLMWhisperer docs.
    """
    key = getattr(settings, "LLMW_API_KEY", None) or os.getenv("LLMWHISPERER_API_KEY", "")
    if not key:
        raise RuntimeError(
            "LLMWhisperer API key is missing. "
            "Set settings.LLMW_API_KEY or LLMWHISPERER_API_KEY."
        )
    return key


def _resolve_base_url() -> str:
    """
    Optional. Leave blank to use the default US v2 base.
    """
    return (
        getattr(settings, "LLMW_BASE", None)
        or os.getenv("LLMWHISPERER_BASE_URL_V2", "")
        or ""  # empty -> client uses default
    )


def _build_client() -> LLMWhispererClientV2:
    return LLMWhispererClientV2(
        api_key=_resolve_api_key(),
        base_url=_resolve_base_url(),
    )


def _assert_file(pdf_path: Path) -> None:
    if not pdf_path.exists() or not pdf_path.is_file():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")


# ---------- Core OCR (sync) ----------

def whisper_pdf_to_text(
    pdf_path: str | Path,
    *,
    pages_to_extract: str = "1-",
    add_line_nos: bool = True,
    page_separator: str = "<<<PAGE>>>",
    wait_timeout: int = 200,
    retries: int = 2,
    retry_backoff_sec: float = 2.0,
) -> Tuple[str, OCRMeta]:
    """
    Extract plain text from a fax/PDF using LLMWhisperer v2 in synchronous mode.

    Returns
    -------
    text : str
        The extracted plain text.
    meta : OCRMeta
        Metadata including whisper hash, status_code, engine, etc.

    Notes
    -----
    - Uses `wait_for_completion=True`, so it blocks until extraction is done or timeout.
    - Adds line numbers (useful for downstream highlighting).
    - `page_separator` is embedded between pages in the returned text.
    - Retries on transient client errors a limited number of times.
    """
    pdf_path = Path(pdf_path)
    _assert_file(pdf_path)

    client = _build_client()

    params: Dict[str, Any] = {
        "file_path": str(pdf_path),
        "wait_for_completion": True,
        "wait_timeout": wait_timeout,
        "pages_to_extract": pages_to_extract,
        "add_line_nos": add_line_nos,
        "page_seperator": page_separator,
    }

    attempt = 0
    last_err: Optional[Exception] = None

    while attempt <= retries:
        try:
            log.debug("LLMWhisperer whisper() call (attempt %d): %s", attempt + 1, params)
            result: Dict[str, Any] = client.whisper(**params)

            status_code = int(result.get("status_code", 0))
            status = str(result.get("status", ""))
            whisper_hash = str(result.get("whisper_hash", ""))

            if status_code not in (200, 202):
                raise RuntimeError(
                    f"Unexpected status_code from whisper: {status_code}, status={status}"
                )

            if status_code == 202:
                log.info("Received 202 with wait_for_completion=True; polling status...")
                _poll_until_processed(client, whisper_hash, wait_timeout)
                result = client.whisper_retrieve(whisper_hash=whisper_hash)
                status_code = int(result.get("status_code", 0))

            extraction = result.get("extraction", {}) or {}
            text = extraction.get("result_text") or ""
            if not isinstance(text, str):
                raise RuntimeError("Extraction result_text missing or not a string.")

            meta: OCRMeta = {
                "engine": "LLMWhispererV2",
                "whisper_hash": whisper_hash,
                "status_code": status_code,
                "pages_to_extract": pages_to_extract,
                "add_line_nos": add_line_nos,
                "page_separator": page_separator,
                "wait_for_completion": True,
                "wait_timeout": wait_timeout,
                "base_url": _resolve_base_url() or "(default)",
            }
            return text, meta

        except LLMWhispererClientException as e:
            last_err = e
            should_retry = e.status_code in (429, 500, 502, 503, 504)
            log.warning(
                "LLMWhisperer error (status=%s). %sretrying... (%d/%d)",
                getattr(e, "status_code", "n/a"),
                "" if should_retry and attempt < retries else "not ",
                attempt,
                retries,
            )
            if not should_retry or attempt >= retries:
                raise
            time.sleep(retry_backoff_sec * max(1, attempt + 1))

        except Exception as e:
            last_err = e
            log.exception("Unexpected OCR error on attempt %d", attempt + 1)
            if attempt >= retries:
                raise
            time.sleep(retry_backoff_sec * max(1, attempt + 1))

        attempt += 1

    # Should not reach; keep for completeness
    raise RuntimeError(f"OCR failed after {retries + 1} attempts: {last_err!r}")

def whisper_pdf_start(
    pdf_path: str | Path,
    *,
    pages_to_extract: str = "1-",
    add_line_nos: bool = True,
    page_separator: str = "<<<PAGE>>>",
) -> OCRMeta:
    """
    Kick off an async whisper job and return metadata (including whisper_hash).
    Use together with `whisper_pdf_poll_until_done()` to retrieve the text later.
    """
    pdf_path = Path(pdf_path)
    _assert_file(pdf_path)

    client = _build_client()
    result = client.whisper(
        file_path=str(pdf_path),
        wait_for_completion=False,
        mode="text",
        output_mode="text",
        pages_to_extract=pages_to_extract,
        add_line_nos=add_line_nos,
        page_seperator=page_separator,
    )

    status_code = int(result.get("status_code", 0))
    if status_code != 202:
        raise RuntimeError(f"Expected 202 for async start, got {status_code}")

    whisper_hash = str(result.get("whisper_hash", ""))
    if not whisper_hash:
        raise RuntimeError("Missing whisper_hash in async start result")
    return OCRMeta(
        engine="LLMWhispererV2",
        whisper_hash=whisper_hash,
        status_code=status_code,
        pages_to_extract=pages_to_extract,
        add_line_nos=add_line_nos,
        page_separator=page_separator,
        wait_for_completion=False,
        base_url=_resolve_base_url() or "(default)",
    )


def whisper_pdf_poll_until_done(
    whisper_hash: str,
    *,
    poll_interval_sec: float = 5.0,
    max_wait_sec: int = 200,
) -> Tuple[str, OCRMeta]:
    """
    Poll an async job until processed, then retrieve text.
    """
    client = _build_client()
    _poll_until_processed(client, whisper_hash, max_wait_sec, poll_interval_sec)

    result = client.whisper_retrieve(whisper_hash=whisper_hash)
    extraction = result.get("extraction", {}) or {}
    text = extraction.get("result_text") or ""
    if not isinstance(text, str):
        raise RuntimeError("Extraction result_text missing or not a string.")

    status_code = int(result.get("status_code", 0))
    return text, OCRMeta(
        engine="LLMWhispererV2",
        whisper_hash=whisper_hash,
        status_code=status_code,
        wait_for_completion=True,
        wait_timeout=max_wait_sec,
        base_url=_resolve_base_url() or "(default)",
    )


def _poll_until_processed(
    client: LLMWhispererClientV2,
    whisper_hash: str,
    max_wait_sec: int,
    poll_interval_sec: float = 5.0,
) -> None:
    """
    Internal helper: poll job status until it becomes 'processed' or time out.
    """
    deadline = time.time() + max_wait_sec
    while True:
        status = client.whisper_status(whisper_hash=whisper_hash)
        s = str(status.get("status", "unknown")).lower()

        if s == "processed":
            return
        if s in {"delivered", "unknown"}:
            return

        if time.time() >= deadline:
            raise TimeoutError(
                f"Timed out waiting for whisper job to process (hash={whisper_hash})."
            )

        time.sleep(poll_interval_sec)

def get_highlight_rect(
    line_metadata: Dict[str, Any],
    line_no: int,
    *,
    target_width: int,
    target_height: int,
) -> HighlightRect:
    """
    Compute a rectangle (page, x1,y1,x2,y2) for drawing highlights in your UI.

    Use with the line metadata returned in the OCR response:
      whisper["extraction"]["line_metadata"][line_no]
    """
    client = _build_client()
    page, x1, y1, x2, y2 = client.get_highlight_rect(
        line_metadata=line_metadata,
        line_no=line_no,
        target_width=target_width,
        target_height=target_height,
    )
    return HighlightRect(page=page, x1=x1, y1=y1, x2=x2, y2=y2)
