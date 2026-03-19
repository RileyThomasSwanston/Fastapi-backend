# app/api/routes/eligibility.py
from fastapi import APIRouter, Query, HTTPException
from typing import List, Dict, Any
from app.schemas.patient import PatientSearchParams, CoverageCheckRequest, CoverageCheckResult

# your services
from app.services.availity.patient_search import query_patients_for_270
from app.services.availity.edi270_helpers import build_coverages_form
from app.services.availity.check_eligibility import check_eligibility
from app.core.config import settings

router = APIRouter(prefix="/peak", tags=["peak"])

@router.get("/eligibility/search", response_model=List[Dict[str, Any]])
async def search_patients(
    patient_id: int | None = Query(None),
    name: str | None = Query(None, description="Matches first OR last name"),
    dob: str | None = Query(None, description="YYYY-MM-DD"),
    member_id: str | None = Query(None),
    insurance_id: int | None = Query(None),
    insurance_name: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    # Mirror your MCP tool search
    params = PatientSearchParams(
        patient_id=patient_id, name=name, dob=dob,
        member_id=member_id, insurance_id=insurance_id,
        insurance_name=insurance_name, limit=limit, offset=offset
    )
    if not any([params.patient_id, params.name, params.dob, params.member_id, params.insurance_id, params.insurance_name]):
        raise HTTPException(status_code=400, detail="Provide at least one search key: patient_id | name | dob | member_id | insurance_id | insurance_name")

    rows = await query_patients_for_270(**params.model_dump())
    return rows

@router.post("/eligibility/check", response_model=CoverageCheckResult)
async def check_coverage(body: CoverageCheckRequest):
    # Direct 270 build & Availity call (no DB search)
    form = {
        "payer_id": body.payer_id,
        "provider_npi": settings.PROVIDER_NPI,
        "member_id": body.member_id,
        "patient_first": body.patient_first,
        "patient_last": body.patient_last,
        "patient_dob": body.patient_dob.isoformat() if hasattr(body.patient_dob, "isoformat") else body.patient_dob,
        "patient_gender": body.patient_gender,
        "subscriber_relationship": body.subscriber_relationship,
        "service_type": "30",
        "patient_state": "FL",
    }
    # form = {
    #     "payer_id": "593222484",
    #     "provider_npi": settings.PROVIDER_NPI,
    #     "member_id": "VFM281185",
    #     "patient_first": "Elyce",
    #     "patient_last": "Edwards",
    #     "patient_dob": "04/10/1961".isoformat(),
    #     "patient_gender": "F",
    #     "subscriber_relationship": "self",
    #     "service_type": "30",
    #     "patient_state": "FL",
    # }
    elig = await check_eligibility(**form)
    return {"search": None, "eligibility": elig}


@router.post("/eligibility/from-db", response_model=CoverageCheckResult)
async def check_coverage_from_db(params: PatientSearchParams):
    # 1) search DB
    if not any([params.patient_id, params.name, params.dob, params.member_id, params.insurance_id, params.insurance_name]):
        raise HTTPException(status_code=400, detail="Provide at least one search key.")

    rows = await query_patients_for_270(**params.model_dump())
    if not rows:
        raise HTTPException(status_code=404, detail="Patient/policy not found")

    # 2) build form from first row
    form = build_coverages_form(rows[0], provider_npi=settings.PROVIDER_NPI)
    # 3) call Availity
    elig = await check_eligibility(**form)
    return {"search": rows, "eligibility": elig}
