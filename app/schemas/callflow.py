# app/schemas/callflow.py
from __future__ import annotations
from typing import Optional, List, Dict, Any, Literal
from pydantic import BaseModel, Field, field_validator
import re
from datetime import date

Language = Literal["en", "es"]

class PatientContext(BaseModel):
    patient_id: Optional[int] = None
    name: Optional[str] = None
    referrer: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    dob: Optional[str] = None
    insurer: Optional[str] = None
    member_id: Optional[str] = None

class CollectedData(BaseModel):
    # Core demographics / language
    language: Optional[Language] = None                   # voice language for the call
    confirmed_identity: Optional[bool] = None
    name_spelled: Optional[str] = None
    dob: Optional[str] = None
    address: Optional[str] = None

    primary_language: Optional[str] = None
    english_ok: Optional[bool] = None
    interpreter_needed: Optional[bool] = None

    # Care context
    recent_hospitalization: Optional[bool] = None
    discharge_date: Optional[str] = None                  # NEW: concrete date like 2025-10-01
    discharged: Optional[bool] = None

    pcp_name: Optional[str] = None
    medical_group: Optional[str] = None

    gate_codes: Optional[str] = None
    lives_alone: Optional[bool] = None
    household_members: Optional[str] = None

    emergency_contact_name: Optional[str] = None
    emergency_contact_phone: Optional[str] = None
    share_with_contact_ok: Optional[bool] = None

    insurer: Optional[str] = None
    hospice_enrolled: Optional[bool] = None
    pets: Optional[str] = None

    lymphedema_awareness: Optional[bool] = None
    hx_swelling: Optional[bool] = None
    current_swelling: Optional[bool] = None
    swelling_location: Optional[str] = None
    skin_description: Optional[str] = None
    sores: Optional[bool] = None
    sore_location: Optional[str] = None

    urgency_1_to_10: Optional[int] = None
    best_phone: Optional[str] = None
    preferred_days: Optional[str] = None
    times_to_avoid: Optional[str] = None
    safety_precautions: Optional[str] = None

    @field_validator("emergency_contact_phone", "best_phone")
    @classmethod
    def normalize_phone(cls, v: Optional[str]) -> Optional[str]:
        if not v:
            return v
        digits = re.sub(r"\D+", "", v)
        if len(digits) < 7:
            return v
        return digits

    @field_validator("urgency_1_to_10")
    @classmethod
    def check_urgency(cls, v: Optional[int]) -> Optional[int]:
        if v is None:
            return v
        return max(1, min(10, v))

class TurnResult(BaseModel):
    done: bool
    speak_text: str                     # What Twilio should say next
    expected_field: Optional[str] = None
    updated_collected: CollectedData = Field(default_factory=CollectedData)
    language: Language = "en"           # voice language choice
    reask: bool = False                 # True when previous answer invalid

class SessionState(BaseModel):
    patient_phone: str
    expected_field: Optional[str] = None
    step: int = 0
    retries: int = 0
    fails: int = 0
    language: Language = "en"
    collected: CollectedData = Field(default_factory=CollectedData)
    transcript: List[Dict[str, str]] = Field(default_factory=list)  # [{"role":"ai"/"user","text": "..."}]
