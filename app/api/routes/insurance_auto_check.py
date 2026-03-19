"""
Insurance Auto-Check API Routes

Endpoints for processing insurance information from PDF extraction
and performing real-time Availity eligibility checks.
"""
from fastapi import APIRouter, HTTPException, Body
from typing import Dict, Any, Optional
import logging

from app.services.fax_PDF.schema import PatientRegistrationPayload
from app.services.insurance.auto_check import process_insurance_from_pdf

router = APIRouter(prefix="/peak", tags=["peak"])
log = logging.getLogger(__name__)


@router.post("/insurance/auto-check/")
async def auto_check_insurance(
    pdf_extraction_result: PatientRegistrationPayload = Body(...),
    patient_id: int = Body(...),
    patient_info: Dict[str, Any] = Body(...),
) -> Dict[str, Any]:
    """
    Process insurance information from PDF extraction and perform Availity eligibility checks.
    
    This endpoint is typically called after PDF extraction when patient information
    is available and we want to automatically check insurance eligibility.
    
    Args:
        pdf_extraction_result: Extracted patient data including insuranceInfo
        patient_id: Patient ID in database
        patient_info: Patient information for Availity check:
            {
                "first_name": str,
                "last_name": str,
                "dob": str (YYYY-MM-DD),
                "gender": str (M/F),
                "state": Optional[str] (defaults to FL)
            }
    
    Returns:
        Processing results with eligibility checks for each insurance
    """
    try:
        # Validate required patient info
        required_fields = ["first_name", "last_name", "dob", "gender"]
        missing = [f for f in required_fields if not patient_info.get(f)]
        if missing:
            raise HTTPException(
                status_code=400,
                detail=f"Missing required patient_info fields: {', '.join(missing)}"
            )
        
        result = await process_insurance_from_pdf(
            pdf_extraction_result=pdf_extraction_result,
            patient_id=patient_id,
            patient_info=patient_info,
        )
        
        return result
    
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Error in insurance auto-check: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")



