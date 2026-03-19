from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class WelcomeCallSessionOut(BaseModel):
    id: int
    patient_id: Optional[int] = None
    patient_phone: str = ""
    patient_name: Optional[str] = None
    patient_language: Optional[str] = None
    status: str = "pending"
    current_question: Optional[str] = None
    answers: Dict[str, Any] = Field(default_factory=dict)
    answered_fields: List[str] = Field(default_factory=list)
    pending_fields: List[str] = Field(default_factory=list)
    transcript: List[Dict[str, Any]] = Field(default_factory=list)
    call_attempts: int = 0
    resume_required: bool = False
    last_call_status: Optional[str] = None
    last_call_sid: Optional[str] = None
    flags: List[str] = Field(default_factory=list)
    end_reason: Optional[str] = None
    updated_at: Optional[datetime] = None

    @classmethod
    def from_db(cls, row: Dict[str, Any]) -> "WelcomeCallSessionOut":
        metadata = row.get("metadata_json") or {}
        return cls(
            id=row["id"],
            patient_id=row.get("patient_id"),
            patient_phone=row.get("patient_phone") or "",
            patient_name=row.get("patient_name"),
            patient_language=row.get("patient_language"),
            status=row.get("status") or "pending",
            current_question=row.get("current_question"),
            answers=row.get("answers") or {},
            answered_fields=row.get("answered_fields") or [],
            pending_fields=row.get("pending_fields") or [],
            transcript=row.get("transcript") or [],
            call_attempts=row.get("call_attempts") or 0,
            resume_required=bool(row.get("resume_required")),
            last_call_status=row.get("last_call_status"),
            last_call_sid=row.get("last_call_sid"),
            flags=metadata.get("flags") or [],
            end_reason=metadata.get("end_reason"),
            updated_at=row.get("updated_at"),
        )
