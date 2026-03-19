import re
from typing import Optional

from .schema import DiagnosisStatus

ACCEPTABLE_DIAGNOSIS_PATTERNS = [
    (re.compile(r"\blymph\s*edema\b", re.IGNORECASE), "Lymphedema"),
    (re.compile(r"\blymphedema\b", re.IGNORECASE), "Lymphedema"),
    (re.compile(r"\bedema\b", re.IGNORECASE), "Edema"),
]

DEFAULT_DIAGNOSIS_LABEL = "Not Edema"


def _build_snippet(source: str, start: int, end: int, window: int = 45) -> Optional[str]:
    """Return a short excerpt around the matched keyword for auditing."""
    if not source:
        return None

    clean_source = source.replace("\r", " ")
    snippet = clean_source[max(0, start - window): min(len(clean_source), end + window)]
    snippet = " ".join(snippet.split())
    return snippet or None


def detect_diagnosis(ocr_text: Optional[str]) -> DiagnosisStatus:
    """
    Look for acceptable diagnoses inside the OCR text.

    Currently we consider edema or lymphedema acceptable. Anything else is tagged
    as not acceptable so downstream consumers can auto-decline.
    """
    if not ocr_text:
        return DiagnosisStatus(diagnosis=DEFAULT_DIAGNOSIS_LABEL, is_acceptable=False)

    for pattern, label in ACCEPTABLE_DIAGNOSIS_PATTERNS:
        match = pattern.search(ocr_text)
        if match:
            snippet = _build_snippet(ocr_text, match.start(), match.end())
            return DiagnosisStatus(
                diagnosis=label,
                is_acceptable=True,
                matched_keyword=match.group(0),
                snippet=snippet,
            )

    return DiagnosisStatus(diagnosis=DEFAULT_DIAGNOSIS_LABEL, is_acceptable=False)

