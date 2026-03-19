from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class EligibilityCheckRequest(BaseModel):
    payerName: str = Field(..., description="Payer display name to search in Stedi")
    providerOrganizationName: str = Field(..., description="Provider organization name")
    providerNpi: str = Field(..., description="Provider NPI")
    subscriberFirstName: str = Field(..., description="Subscriber first name")
    subscriberLastName: str = Field(..., description="Subscriber last name")
    subscriberDateOfBirth: str = Field(..., description="DOB as MM/DD/YYYY or YYYY-MM-DD")
    memberId: Optional[str] = Field(None, description="Optional member ID")
    patientId: str = Field(..., description="External patient ID (Peak ID / UUID)")
    includeRaw: bool = Field(False, description="Include trimmed Stedi response")

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    @field_validator(
        "payerName",
        "providerOrganizationName",
        "providerNpi",
        "subscriberFirstName",
        "subscriberLastName",
        "subscriberDateOfBirth",
        "patientId",
    )
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v or not str(v).strip():
            raise ValueError("field is required")
        return str(v).strip()


class EligibilityCheckResponse(BaseModel):
    coverageStatus: Literal["ACTIVE", "INACTIVE", "UNKNOWN"]
    effectiveDate: Optional[str] = None
    endDate: Optional[str] = None
    copay: Optional[str] = None
    copayDetails: List[Dict[str, Any]] = Field(default_factory=list)
    deductible: Optional[str] = None
    planInfo: Optional[str] = None
    planInfoDetails: List[Dict[str, Any]] = Field(default_factory=list)
    insuranceStatus: Optional[str] = None
    errorMessages: List[str] = Field(default_factory=list)
    payerIdUsed: str
    checkedAt: datetime
    raw: Optional[Dict[str, Any]] = None


class BatchEligibilityItemIn(BaseModel):
    rowId: str = Field(..., description="Frontend row identifier")
    payerName: str
    providerOrganizationName: str
    providerNpi: str
    subscriberFirstName: str
    subscriberLastName: str
    subscriberDateOfBirth: str
    memberId: Optional[str] = None
    patientId: str
    patientName: Optional[str] = None
    insuranceCompany: Optional[str] = None

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    @field_validator(
        "rowId",
        "payerName",
        "providerOrganizationName",
        "providerNpi",
        "subscriberFirstName",
        "subscriberLastName",
        "subscriberDateOfBirth",
        "patientId",
    )
    @classmethod
    def item_required_not_blank(cls, v: str) -> str:
        if not v or not str(v).strip():
            raise ValueError("field is required")
        return str(v).strip()


class BatchEligibilitySubmitRequest(BaseModel):
    items: List[BatchEligibilityItemIn] = Field(default_factory=list)
    batchName: Optional[str] = None
    includeRaw: bool = False

    @field_validator("items")
    @classmethod
    def require_items(cls, v: List[BatchEligibilityItemIn]) -> List[BatchEligibilityItemIn]:
        if not v:
            raise ValueError("items is required")
        return v


class EligibilityResultSummary(BaseModel):
    coverageStatus: Literal["ACTIVE", "INACTIVE", "UNKNOWN"]
    effectiveDate: Optional[str] = None
    endDate: Optional[str] = None
    copay: Optional[str] = None
    copayDetails: List[Dict[str, Any]] = Field(default_factory=list)
    deductible: Optional[str] = None
    planInfo: Optional[str] = None
    planInfoDetails: List[Dict[str, Any]] = Field(default_factory=list)
    insuranceStatus: Optional[str] = None
    checkedAt: datetime
    payerIdUsed: Optional[str] = None
    errorMessages: List[str] = Field(default_factory=list)
    raw: Optional[Dict[str, Any]] = None


class BatchEligibilityItemStatus(BaseModel):
    rowId: str
    status: Literal["pending", "completed", "failed"]
    lastVerificationId: Optional[str] = None
    error: Optional[str] = None
    result: Optional[EligibilityResultSummary] = None


class BatchEligibilitySubmitResponse(BaseModel):
    batchId: str
    stediBatchId: Optional[str] = None
    total: int
    pending: int
    completed: int
    failed: int
    items: List[BatchEligibilityItemStatus]


class BatchEligibilityStatusResponse(BaseModel):
    batchId: str
    stediBatchId: Optional[str] = None
    total: int
    pending: int
    completed: int
    failed: int
    items: List[BatchEligibilityItemStatus]


class PayerNameResolveRequest(BaseModel):
    payerIds: List[str] = Field(default_factory=list)

    @field_validator("payerIds")
    @classmethod
    def validate_payer_ids(cls, value: List[str]) -> List[str]:
        cleaned = [str(v).strip() for v in value if str(v).strip()]
        if not cleaned:
            raise ValueError("payerIds is required")
        return cleaned


class PayerNameResolvedItem(BaseModel):
    payerId: str
    payerName: str


class PayerNameResolveResponse(BaseModel):
    items: List[PayerNameResolvedItem] = Field(default_factory=list)
    unresolvedPayerIds: List[str] = Field(default_factory=list)


