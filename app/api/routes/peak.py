import httpx
from fastapi import APIRouter, HTTPException, status, Depends, Body, Request, Query
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel
from ...core.config import settings
from fastapi.exceptions import RequestValidationError
import logging
from pathlib import Path
from typing import Optional

from app.schemas.peak import InsuranceReplaceIn, ProgramOut
from app.services.peak.insurance import (
    replace_patient_insurances,
    replace_insurances_and_program,
    upsert_program,
    fetch_patient_program,
    list_patient_insurances,
)
from app.services.peak.status import fetch_patient_status, fetch_latest_status_by_patient_ids
from app.services.fax_PDF.storage import load_pdf_bytes, load_result

router = APIRouter(prefix="/peak", tags=["peak"])
log = logging.getLogger(__name__)

class PeakLoginBody(BaseModel):
    email: str
    password: str

@router.post("/login")
async def peak_login(body: PeakLoginBody):
    """Proxy PEAK login; returns the raw PEAK JSON (token, user, etc.)."""
    url = f"{settings.PEAK_API_BASE}/v1/users/login"
    async with httpx.AsyncClient(timeout=15) as client:
        try:
            resp = await client.post(url, json=body.model_dump())
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise HTTPException(
                status_code=exc.response.status_code,
                detail=exc.response.text,
            )
    return resp.json()


@router.put("/patients/{patient_id}/insurances")
async def put_patient_insurances(patient_id: int, payload: InsuranceReplaceIn):
    try:
        # Handle replacing insurances
        # Convert Pydantic models to dicts using model_dump() (Pydantic v2 compatible)
        # Handle empty data array - this is valid (means delete all insurances)
        insurance_items = [i.model_dump() for i in (payload.data or [])]
        
        log.info(f"Updating insurances for patient {patient_id}: {len(insurance_items)} items")
        
        # Check if we need to update program as well
        needs_program_update = (
            payload.program is not None
            or payload.startOfCareDate is not None
            or payload.status is not None
        )
        
        # Use combined function to do both operations in a single transaction
        # This reduces connection usage from 2 connections to 1 connection
        if needs_program_update:
            result = replace_insurances_and_program(
                patient_id=patient_id,
                insurance_items=insurance_items,
                program=payload.program,
                start_at=payload.startOfCareDate,
                status=payload.status,
            )
            # Normalize result format for backward compatibility
            result = {
                "deleted": result.get("deleted_insurances", 0),
                "inserted": result.get("inserted_insurances", 0),
            }
        else:
            result = replace_patient_insurances(
                patient_id,
                insurance_items
            )
        
        log.info(f"Successfully updated insurances for patient {patient_id}: deleted={result.get('deleted')}, inserted={result.get('inserted')}")
        return {"patient_id": patient_id, **result}
    except RequestValidationError as e:
        # This will log the specific validation error
        log.error(f"Validation error updating insurances for patient {patient_id}: {e.errors()}")
        raise HTTPException(status_code=422, detail=e.errors())
    except ValueError as e:
        # Handle validation errors from the service layer
        log.error(f"Value error updating insurances for patient {patient_id}: {str(e)}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        log.error(f"Error updating insurances for patient {patient_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to update insurances: {str(e)}")

@router.get("/patients/{patient_id}/insurances")
async def get_patient_insurances(patient_id: int):
    items = list_patient_insurances(patient_id)
    return {"patient_id": patient_id, "data": items}

@router.get("/patients/{patient_id}/program", response_model=ProgramOut)
def get_patient_program(patient_id: int):
    data = fetch_patient_program(patient_id)
    return data

@router.get("/patients/{patient_id}/status")
async def get_patient_status(patient_id: int):
    res = fetch_patient_status(patient_id)
    if not res:
        raise HTTPException(status_code=404, detail="Patient status not found")
    return res

@router.post("/patients/statuses")
async def get_all_status(ids: list[int] = Body(..., embed=True)):
    rows = fetch_latest_status_by_patient_ids(ids)
    # return map: { patient_id: {status_id, status_name, ...} }
    return { r["patient_id"]: {
                "status_id": r["status_id"],
                "status_name": r["status_name"],
                "is_active": r["is_active"],
                "updated_at": r["updated_at"],
            } for r in rows }

@router.get("/pdf/job/{job_id}")
async def get_pdf_by_job_id(job_id: str):
    """
    Get PDF file by job_id (from OCR upload).
    Serves PDFs uploaded during patient intake (S3-first, local fallback).
    """
    try:
        pdf_bytes = load_pdf_bytes(job_id)
        if not pdf_bytes:
            raise HTTPException(status_code=404, detail=f"PDF not found for job_id: {job_id}")

        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'inline; filename="insurance_{job_id}.pdf"',
                "Cache-Control": "public, max-age=3600"
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Error serving PDF for job_id {job_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to serve PDF: {str(e)}")

@router.get("/pdf/key/{key:path}")
async def get_pdf_by_s3_key(key: str):
    """
    Get PDF file directly from S3 using the asset key.
    This is the most direct method if we have S3 credentials.
    """
    try:
        if not settings.AWS_ACCESS_KEY_ID or not settings.AWS_SECRET_ACCESS_KEY:
            raise HTTPException(
                status_code=503, 
                detail="S3 credentials not configured. Cannot access files directly."
            )
        
        import boto3
        from botocore.exceptions import ClientError
        
        s3_client = boto3.client(
            's3',
            aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
            aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
            region_name=settings.AWS_REGION
        )
        
        try:
            response = s3_client.get_object(
                Bucket=settings.S3_BUCKET_NAME,
                Key=key
            )
            pdf_bytes = response['Body'].read()
            
            # Extract filename from key if possible
            filename = key.split('/')[-1] if '/' in key else f"file_{key[-8:]}.pdf"
            
            return Response(
                content=pdf_bytes,
                media_type="application/pdf",
                headers={
                    "Content-Disposition": f'inline; filename="{filename}"',
                    "Cache-Control": "public, max-age=3600"
                }
            )
        except ClientError as e:
            error_code = e.response.get('Error', {}).get('Code', '')
            if error_code == 'NoSuchKey':
                raise HTTPException(status_code=404, detail=f"PDF file not found in S3 for key: {key}")
            elif error_code == 'AccessDenied':
                raise HTTPException(
                    status_code=403, 
                    detail=f"Access denied to S3 key: {key}. Check IAM permissions."
                )
            else:
                raise HTTPException(
                    status_code=500,
                    detail=f"S3 error: {e.response.get('Error', {}).get('Message', str(e))}"
                )
    except HTTPException:
        raise
    except ImportError:
        raise HTTPException(
            status_code=503,
            detail="boto3 not installed. Please install boto3 to enable S3 access."
        )
    except Exception as e:
        log.error(f"Error fetching PDF from S3 for key {key}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to fetch PDF from S3: {str(e)}")

@router.get("/pdf/{file_id}")
async def get_pdf_by_file_id(
    file_id: int, 
    request: Request,
    patient_id: Optional[int] = Query(None, description="Optional patient ID"),
    key: Optional[str] = Query(None, description="S3 asset key (if available)")
):
    """
    Get PDF file by file ID.
    Tries to fetch from S3 directly if credentials are available,
    otherwise proxies to the main backend API.
    
    Args:
        file_id: The file ID from patient's insuranceFiles
        patient_id: Optional patient ID
        key: Optional S3 asset key (from asset.key field)
    """
    try:
        # Try S3 direct access first if we have credentials and key
        if key and settings.AWS_ACCESS_KEY_ID and settings.AWS_SECRET_ACCESS_KEY:
            try:
                import boto3
                from botocore.exceptions import ClientError
                
                s3_client = boto3.client(
                    's3',
                    aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
                    aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
                    region_name=settings.AWS_REGION
                )
                
                try:
                    response = s3_client.get_object(
                        Bucket=settings.S3_BUCKET_NAME,
                        Key=key
                    )
                    pdf_bytes = response['Body'].read()
                    
                    return Response(
                        content=pdf_bytes,
                        media_type="application/pdf",
                        headers={
                            "Content-Disposition": f'inline; filename="insurance_{file_id}.pdf"',
                            "Cache-Control": "public, max-age=3600"
                        }
                    )
                except ClientError as e:
                    error_code = e.response.get('Error', {}).get('Code', '')
                    if error_code == 'NoSuchKey':
                        log.warning(f"S3 key not found: {key}")
                    else:
                        log.warning(f"S3 access error for key {key}: {e}")
                    # Fall through to proxy method
            except ImportError:
                log.warning("boto3 not installed, falling back to proxy method")
            except Exception as e:
                log.warning(f"Direct S3 access failed: {e}, falling back to proxy")
        
        # Fallback: Proxy request to main backend API
        auth_header = request.headers.get("Authorization") if request else None
        
        if not auth_header:
            raise HTTPException(status_code=401, detail="Authorization header required")
        
        main_backend_url = settings.PEAK_API_BASE.rstrip("/")
        
        # Try different endpoint patterns
        endpoints_to_try = []
        
        if patient_id:
            endpoints_to_try.append(f"{main_backend_url}/v1/patient/{patient_id}/patientFile/{file_id}/download")
            endpoints_to_try.append(f"{main_backend_url}/v1/patient/{patient_id}/patientFile/{file_id}")
        
        # Generic endpoint (main backend should handle lookup)
        endpoints_to_try.append(f"{main_backend_url}/v1/patientFile/{file_id}/download")
        endpoints_to_try.append(f"{main_backend_url}/v1/patientFile/{file_id}")
        
        async with httpx.AsyncClient(timeout=30.0) as client:
            last_error = None
            for url in endpoints_to_try:
                try:
                    response = await client.get(
                        url,
                        headers={"Authorization": auth_header},
                        follow_redirects=True
                    )
                    response.raise_for_status()
                    
                    return Response(
                        content=response.content,
                        media_type="application/pdf",
                        headers={
                            "Content-Disposition": f'inline; filename="insurance_{file_id}.pdf"',
                            "Cache-Control": "public, max-age=3600"
                        }
                    )
                except httpx.HTTPStatusError as e:
                    last_error = e
                    if e.response.status_code == 404:
                        continue  # Try next endpoint
                    log.warning(f"Endpoint {url} returned {e.response.status_code}: {e.response.text}")
                    continue
                except Exception as e:
                    last_error = e
                    continue
            
            # All endpoints failed
            if last_error:
                if isinstance(last_error, httpx.HTTPStatusError) and last_error.response.status_code == 404:
                    raise HTTPException(status_code=404, detail=f"PDF file not found for file_id: {file_id}")
                raise HTTPException(
                    status_code=500,
                    detail=f"Failed to fetch PDF from backend: {str(last_error)}"
                )
            else:
                raise HTTPException(status_code=404, detail=f"PDF file not found for file_id: {file_id}")
                
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Error fetching PDF for file_id {file_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to fetch PDF: {str(e)}")
