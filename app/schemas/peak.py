
# app/schemas/peak.py
from pydantic import BaseModel, Field, field_validator
from typing import Optional, List, Dict, Any
from datetime import datetime, date

class InsuranceItem(BaseModel):
    insurance_id: int
    hierarchy: int
    subscriber_id: Optional[str] = ""
    relationship_with: Optional[str] = ""
    effective_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    # Eligibility verification timestamp (UI: lastVerificationDate)
    update_at: Optional[datetime] = None
    
    @field_validator('effective_at', 'end_at', 'update_at', mode='before')
    @classmethod
    def parse_datetime(cls, v):
        """Parse ISO string to datetime, or return None if empty/null"""
        if v is None or v == "":
            return None
        if isinstance(v, str):
            # Pydantic v2 should handle ISO strings automatically, but we'll be explicit
            # Handle 'Z' suffix (UTC) by replacing with +00:00
            if v.endswith('Z'):
                v = v[:-1] + '+00:00'
            try:
                return datetime.fromisoformat(v)
            except ValueError:
                # If parsing fails, return None instead of raising
                return None
        return v

class InsuranceReplaceIn(BaseModel):
    status: Optional[str] = None
    program: Optional[str] = None
    startOfCareDate: Optional[datetime] = None
    data: List[InsuranceItem] = []
    
    @field_validator('startOfCareDate', mode='before')
    @classmethod
    def parse_start_of_care_date(cls, v):
        """Parse ISO string to datetime, or return None if empty/null"""
        if v is None or v == "":
            return None
        if isinstance(v, str):
            # Handle 'Z' suffix (UTC) by replacing with +00:00
            if v.endswith('Z'):
                v = v[:-1] + '+00:00'
            try:
                return datetime.fromisoformat(v)
            except ValueError:
                return None
        return v
    
class ProgramOut(BaseModel):
    patient_id: int
    program: Optional[str] = None
    start_at: Optional[datetime] = None
    status: Optional[str] = None
    
