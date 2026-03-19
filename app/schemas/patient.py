# app/schemas/peak.py
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
from datetime import datetime, date

class PatientSearchParams(BaseModel):
    patient_id: Optional[int] = Field(None, description="Patient.id")
    name: Optional[str] = Field(None, description="First/last name substring")
    dob: Optional[date] = None
    member_id: Optional[str] = None
    insurance_id: Optional[int] = None
    insurance_name: Optional[str] = None
    limit: int = 50
    offset: int = 0

class CoverageCheckRequest(BaseModel):
    payer_id: Optional[str] = None
    insurance_name: Optional[str] = None

    member_id: str
    subscriber_relationship: str  # '18','01','19',...
    patient_first: str
    patient_last: str
    patient_dob: date
    patient_gender: str           # 'M','F','U'
    patient_state: Optional[str] = None
    group_number: Optional[str]  = None

    provider_npi: Optional[str] = None
    service_type: str = "30"
    as_of: Optional[date] = None

class CoverageCheckResult(BaseModel):
    search: Optional[List[Dict[str, Any]]] = None
    eligibility: Dict[str, Any]