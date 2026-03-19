# app/peak/llmw_upload.py
from fastapi import APIRouter, UploadFile, File, HTTPException, BackgroundTasks, Request
from fastapi.responses import JSONResponse
import logging
import asyncio

from typing import Dict
from app.services.fax_PDF.storage import (
    save_pdf, save_result, load_result, 
    save_status, get_status, JobStatus, fax_pdf_s3_key
)
from app.services.fax_PDF.ocr import whisper_pdf_to_text
from app.services.fax_PDF.extract import run_claude
from app.services.fax_PDF.diagnosis import detect_diagnosis
from app.services.fax_PDF.normalize import norm_date, norm_phone, norm_zip, norm_gender, norm_contact_type, norm_relationship, norm_ict_type, norm_ict_name
from app.services.fax_PDF.validators import valid_dob, valid_phone, valid_zip, valid_state, valid_email
from app.services.fax_PDF.schema import ExtractResult, PatientRegistrationPayload
from app.core.config import settings

router = APIRouter(prefix="/peak", tags=["peak"])
log = logging.getLogger(__name__)

@router.get("/health/upload")
async def upload_health():
    """Health check endpoint to verify upload service configuration."""
    health_status = {
        "service": "upload-pdf",
        "status": "ok",
        "checks": {}
    }
    
    # Check LLMW API key
    if settings.LLMW_API_KEY:
        health_status["checks"]["llmw_api_key"] = "configured"
    else:
        health_status["checks"]["llmw_api_key"] = "missing"
        health_status["status"] = "error"
    
    # Check Claude API key
    if settings.ANTHROPIC_API_KEY:
        health_status["checks"]["anthropic_api_key"] = "configured"
    else:
        health_status["checks"]["anthropic_api_key"] = "missing"
        health_status["status"] = "error"
    
    return health_status

def apply_normalizers(d: Dict) -> Dict:
    d["dob"] = norm_date(d.get("dob"))
    d["receivedDate"] = norm_date(d.get("receivedDate"))
    d["homePhone"] = norm_phone(d.get("homePhone"))
    d["mobilePhone"] = norm_phone(d.get("mobilePhone"))
    d["workPhone"] = norm_phone(d.get("workPhone"))
    addr = d.get("addressInformation") or {}
    addr["zipCode"] = norm_zip(addr.get("zipCode"))
    d["addressInformation"] = addr
    d["gender"] = norm_gender(d.get("gender"))
    
    # Normalize emergency contact fields
    emergency_contacts = d.get("emergencyContacts") or []
    for contact in emergency_contacts:
        if isinstance(contact, dict):
            contact["phoneNumber"] = norm_phone(contact.get("phoneNumber"))
            contact["contactType"] = norm_contact_type(contact.get("contactType"))
            contact["relationshipToPatient"] = norm_relationship(contact.get("relationshipToPatient"))
    d["emergencyContacts"] = emergency_contacts
    
    # Normalize ICT contact fields
    ict_contacts = d.get("ictContacts") or []
    for contact in ict_contacts:
        if isinstance(contact, dict):
            contact["name"] = norm_ict_name(contact.get("name"))
            contact["type"] = norm_ict_type(contact.get("type"))
            contact["phoneNumber"] = norm_phone(contact.get("phoneNumber"))
            contact["faxPhone"] = norm_phone(contact.get("faxPhone"))
    d["ictContacts"] = ict_contacts
    
    return d

def compute_review_flag(data: Dict, conf: Dict) -> bool:
    # Early return if confidence is low
    if any((conf.get(k, 1.0) < settings.RESULT_MIN_CONF) for k in conf.keys()):
        return True
    
    # Check critical patient fields first (most likely to fail)
    if not valid_dob(data.get("dob")):
        return True
    
    # Validate address
    addr = data.get("addressInformation", {})
    if addr.get("state") and not valid_state(addr["state"]):
        return True
    if addr.get("zipCode") and not valid_zip(addr["zipCode"]):
        return True
    
    # Validate patient contact info
    if data.get("email") and not valid_email(data["email"]):
        return True
    if data.get("homePhone") and not valid_phone(data["homePhone"]):
        return True
    if data.get("mobilePhone") and not valid_phone(data["mobilePhone"]):
        return True
    if data.get("workPhone") and not valid_phone(data["workPhone"]):
        return True
    
    # Validate emergency contact fields
    for contact in data.get("emergencyContacts") or []:
        if isinstance(contact, dict):
            if contact.get("phoneNumber") and not valid_phone(contact["phoneNumber"]):
                return True
            if contact.get("email") and not valid_email(contact["email"]):
                return True
    
    # Validate ICT contact fields
    for contact in data.get("ictContacts") or []:
        if isinstance(contact, dict):
            if contact.get("phoneNumber") and not valid_phone(contact["phoneNumber"]):
                return True
            if contact.get("faxPhone") and not valid_phone(contact["faxPhone"]):
                return True
            if contact.get("emailAddress") and not valid_email(contact["emailAddress"]):
                return True
    
    return False

def _process_pdf_sync(job_id: str, pdf_path: str):
    """
    Synchronous PDF processing function to run in background task.
    This performs the actual OCR, extraction, and processing.
    """
    try:
        save_status(job_id, JobStatus.PROCESSING)
        log.info(f"Background processing started for job {job_id}")
        
        # 1) OCR - Extract text from PDF
        try:
            log.info(f"Starting OCR processing for job {job_id}")
            ocr_text, _ = whisper_pdf_to_text(str(pdf_path))
            log.info(f"OCR completed successfully for job {job_id}, extracted {len(ocr_text)} characters")
        except RuntimeError as e:
            error_msg = str(e)
            if "API key is missing" in error_msg or "LLMWhisperer API key" in error_msg:
                log.error(f"LLMW API key validation failed for job {job_id}: {e}")
                save_status(job_id, JobStatus.FAILED, "Service configuration error: LLMWhisperer API key is invalid or missing.")
                return
            log.error(f"OCR failed for job {job_id}: {e}", exc_info=True)
            save_status(job_id, JobStatus.FAILED, f"Failed to extract text from PDF: {str(e)}")
            return
        except Exception as e:
            log.error(f"OCR failed for job {job_id}: {e}", exc_info=True)
            save_status(job_id, JobStatus.FAILED, f"Failed to extract text from PDF: {str(e)}")
            return

        # 2) Claude extraction - Extract structured data from text
        try:
            log.info(f"Starting Claude extraction for job {job_id}")
            result = run_claude(ocr_text)
            log.info(f"Claude extraction completed for job {job_id}")
        except Exception as e:
            log.error(f"Claude extraction failed for job {job_id}: {e}", exc_info=True)
            save_status(job_id, JobStatus.FAILED, f"Failed to extract data from PDF: {str(e)}")
            return
        
        data = result.get("data") or {}
        conf = result.get("field_confidence") or {}
        
        # Ensure emergencyContacts defaults to empty list if missing
        if "emergencyContacts" not in data:
            data["emergencyContacts"] = []
        
        # Ensure ictContacts defaults to empty list if missing
        if "ictContacts" not in data:
            data["ictContacts"] = []
        
        # Ensure insuranceInfo defaults to empty list if missing
        if "insuranceInfo" not in data:
            data["insuranceInfo"] = []

        # 3) Normalize/validate
        data = apply_normalizers(data)
        needs_review = compute_review_flag(data, conf)

        # Detect diagnosis status
        diagnosis_status = detect_diagnosis(ocr_text)
        data["diagnosisStatus"] = diagnosis_status.model_dump()

        # 4) Persist + save status
        try:
            payload = ExtractResult(
                job_id=job_id,
                data=PatientRegistrationPayload(**data),
                field_confidence=conf,
                needs_review=needs_review,
                notes="Low-confidence fields require review." if needs_review else None,
            )
            save_result(job_id, payload.model_dump())
            save_status(job_id, JobStatus.COMPLETED)
            log.info(f"Successfully processed PDF upload for job {job_id}")
        except Exception as e:
            log.error(f"Failed to create payload for job {job_id}: {e}", exc_info=True)
            save_status(job_id, JobStatus.FAILED, f"Failed to process extracted data: {str(e)}")
    except Exception as e:
        log.error(f"Unexpected error in background PDF processing (job {job_id}): {e}", exc_info=True)
        save_status(job_id, JobStatus.FAILED, f"Internal server error: {str(e)}")

@router.options("/upload-pdf/")
async def upload_pdf_options(request: Request):
    """Handle CORS preflight requests for upload endpoint."""
    origin = request.headers.get("origin")
    response = JSONResponse(content={})
    if origin:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "*"
        response.headers["Access-Control-Max-Age"] = "86400"
    return response

@router.post("/upload-pdf/")
async def ingest(
    file: UploadFile = File(...), 
    background_tasks: BackgroundTasks = BackgroundTasks()
):
    """
    Upload and process a PDF file.
    For large files (>50MB), returns immediately with job_id and status='processing'.
    Processing happens in background. Use /upload-pdf/{job_id}/status to check status.
    For small files, processes synchronously and returns result immediately (backward compatible).
    """
    job_id = None
    try:
        # Early validation - check API key configuration
        if not settings.LLMW_API_KEY:
            log.error("LLMW_API_KEY is not configured. Please set LLMWHISPERER_API_KEY environment variable.")
            raise HTTPException(
                status_code=503,
                detail="Service configuration error: LLMWhisperer API key is missing. Please contact administrator."
            )
        
        # Read file content
        raw = await file.read()
        if len(raw) == 0:
            raise HTTPException(
                status_code=400,
                detail="Uploaded file is empty"
            )
        
        # Check file size limit
        max_size_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
        if len(raw) > max_size_bytes:
            raise HTTPException(
                status_code=400,
                detail=f"File size exceeds maximum allowed size of {settings.MAX_UPLOAD_MB}MB"
            )
        
        # Save PDF file (fast operation - happens in milliseconds)
        job_id, pdf_path = save_pdf(raw)
        file_size_mb = len(raw) / (1024 * 1024)
        log.info(f"PDF uploaded for job {job_id}, file size: {file_size_mb:.2f} MB")
        
        # CRITICAL: ALL files process asynchronously to prevent Heroku 30-second timeout
        # Even 1MB+ files take >30 seconds with LLM Whisperer, which exceeds Heroku's limit
        # Processing PDFs is CPU/API-intensive and cannot complete within Heroku's timeout
        # Therefore, we ALWAYS return immediately and process in background
        
        save_status(job_id, JobStatus.PENDING)
        background_tasks.add_task(_process_pdf_sync, job_id, str(pdf_path))
        
        log.info(f"File queued for async processing: job {job_id}, {file_size_mb:.2f} MB")
        
        # Return 202 immediately (within seconds, well before 30s timeout)
        # This ensures CORS headers are sent and prevents 503 errors
        # Frontend will need to poll /api/peak/upload-pdf/{job_id}/status for results
        return JSONResponse(
            status_code=202,  # Accepted - processing in background
            content={
                "job_id": job_id,
                "status": "processing",
                "s3_key": fax_pdf_s3_key(job_id),
                "file_size_mb": round(file_size_mb, 2),
                "message": f"File uploaded successfully ({file_size_mb:.2f} MB). Processing in background.",
                "status_url": f"/api/peak/upload-pdf/{job_id}/status",
                "result_url": f"/api/peak/upload-pdf/{job_id}/result"
            }
        )
    
    except HTTPException:
        # Re-raise HTTPException as-is (exception handlers will add CORS headers)
        raise
    except Exception as e:
        # Catch any unexpected exceptions
        log.error(f"Unexpected error in PDF upload (job {job_id}): {e}", exc_info=True)
        if job_id:
            save_status(job_id, JobStatus.FAILED, str(e))
        raise HTTPException(
            status_code=500,
            detail=f"Internal server error: {str(e)}"
        )

@router.get("/upload-pdf/{job_id}/status")
async def get_upload_status(job_id: str):
    """Get the processing status of an uploaded PDF."""
    status_info = get_status(job_id)
    if not status_info:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
    
    response = {
        "job_id": job_id,
        "status": status_info["status"]
    }
    
    if status_info.get("error"):
        response["error"] = status_info["error"]
    
    # If completed, optionally include result
    if status_info["status"] == JobStatus.COMPLETED.value:
        result = load_result(job_id)
        if result:
            response["result"] = result
    
    return response

@router.get("/upload-pdf/{job_id}/result")
async def get_upload_result(job_id: str):
    """Get the processing result of a completed PDF upload."""
    status_info = get_status(job_id)
    if not status_info:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
    
    if status_info["status"] == JobStatus.PROCESSING.value:
        raise HTTPException(status_code=202, detail="Processing in progress. Please check status endpoint.")
    
    if status_info["status"] == JobStatus.PENDING.value:
        raise HTTPException(status_code=202, detail="Processing has not started yet.")
    
    if status_info["status"] == JobStatus.FAILED.value:
        raise HTTPException(
            status_code=500,
            detail=status_info.get("error", "Processing failed")
        )
    
    if status_info["status"] != JobStatus.COMPLETED.value:
        raise HTTPException(status_code=500, detail=f"Unknown status: {status_info['status']}")
    
    result = load_result(job_id)
    if not result:
        raise HTTPException(status_code=404, detail="Result not found for completed job")
    
    return result