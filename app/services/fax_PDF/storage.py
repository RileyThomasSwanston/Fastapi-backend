import hashlib
import json
import logging
from enum import Enum
from pathlib import Path
from typing import Any

from app.core.config import settings

DATA = Path("data")
PDFS = DATA / "pdfs"
RESULTS = DATA / "results"
PAGES = DATA / "pages"
STATUS = DATA / "status"
for d in (DATA, PDFS, RESULTS, PAGES, STATUS):
    d.mkdir(parents=True, exist_ok=True)

log = logging.getLogger(__name__)

class JobStatus(str, Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"

def sha1_bytes(b: bytes) -> str:
    return hashlib.sha1(b).hexdigest()

def fax_pdf_s3_key(job_id: str) -> str:
    prefix = (settings.S3_FAX_PDF_PREFIX or "fax-pdf").strip().strip("/")
    return f"{prefix}/{job_id}.pdf"

def _can_use_s3() -> bool:
    return bool(
        settings.AWS_ACCESS_KEY_ID
        and settings.AWS_SECRET_ACCESS_KEY
        and settings.S3_BUCKET_NAME
    )

def _s3_client():
    import boto3

    return boto3.client(
        "s3",
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
        region_name=settings.AWS_REGION,
    )

def save_pdf(bytes_: bytes) -> tuple[str, Path]:
    jid = sha1_bytes(bytes_)
    path = PDFS / f"{jid}.pdf"
    if not path.exists():
        path.write_bytes(bytes_)

    if _can_use_s3():
        try:
            client = _s3_client()
            client.put_object(
                Bucket=settings.S3_BUCKET_NAME,
                Key=fax_pdf_s3_key(jid),
                Body=bytes_,
                ContentType="application/pdf",
            )
        except Exception as exc:
            # Keep local fallback working even if S3 upload fails.
            log.warning("Failed to upload fax PDF to S3 for job %s: %s", jid, exc)

    return jid, path

def load_pdf_bytes(job_id: str) -> bytes | None:
    if _can_use_s3():
        try:
            client = _s3_client()
            res = client.get_object(Bucket=settings.S3_BUCKET_NAME, Key=fax_pdf_s3_key(job_id))
            return res["Body"].read()
        except Exception as exc:
            log.warning("Failed to read fax PDF from S3 for job %s: %s", job_id, exc)

    local_path = PDFS / f"{job_id}.pdf"
    return local_path.read_bytes() if local_path.exists() else None

def save_status(job_id: str, status: JobStatus, error: str | None = None) -> Path:
    """Save job status."""
    status_data = {
        "job_id": job_id,
        "status": status.value,
        "error": error
    }
    p = STATUS / f"{job_id}.json"
    p.write_text(json.dumps(status_data, indent=2), encoding="utf-8")
    return p

def get_status(job_id: str) -> dict | None:
    """Get job status."""
    p = STATUS / f"{job_id}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text())

def save_result(job_id: str, obj: Any) -> Path:
    p = RESULTS / f"{job_id}.json"
    p.write_text(json.dumps(obj, indent=2), encoding="utf-8")
    return p

def load_result(job_id: str) -> dict | None:
    p = RESULTS / f"{job_id}.json"
    return json.loads(p.read_text()) if p.exists() else None
