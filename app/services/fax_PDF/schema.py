# app/schema.py
from pydantic import BaseModel, Field, EmailStr
from typing import Optional, List

class Address(BaseModel):
    streetNumber: Optional[str] = None
    streetName: Optional[str] = None
    unit: Optional[str] = None
    city: Optional[str] = None
    county: Optional[str] = None
    state: Optional[str] = None
    zipCode: Optional[str] = None
    country: Optional[str] = None

class InsuranceInfo(BaseModel):
    payerName: Optional[str] = None
    memberId: Optional[str] = None
    groupNumber: Optional[str] = None
    planType: Optional[str] = None  # "Medicare Advantage", "Medicaid", "Commercial", "PPO MAPD", "D-SNP", "Straight Medicare"
    originalMedicareId: Optional[str] = None  # Universal Medicare ID
    effectiveDate: Optional[str] = None  # YYYY-MM-DD
    terminationDate: Optional[str] = None  # YYYY-MM-DD
    subscriberRelationship: Optional[str] = None  # "self", "spouse", "child", etc.
    subscriberFirstName: Optional[str] = None
    subscriberLastName: Optional[str] = None
    subscriberDob: Optional[str] = None  # YYYY-MM-DD

class Insurance(BaseModel):
    payer: Optional[str] = None
    memberId: Optional[str] = None
    groupId: Optional[str] = None

class EmergencyContact(BaseModel):
    contactType: Optional[str] = None  # "Emergency Contact", "Caregiver", or "Both"
    name: Optional[str] = None
    email: Optional[EmailStr] = None
    phoneNumber: Optional[str] = None
    relationshipToPatient: Optional[str] = None  # One of: None, Aunt, Caretaker, Cousin, Daughter, Fiancé, Friend, Other, Parent, Relative, Sibling, Son, Spouse

class ICTContact(BaseModel):
    type: Optional[str] = None  # "Authorizing PCP", "Referring PCP", "Specialist", "Insurance CM", or null
    name: Optional[str] = None
    group: Optional[str] = None
    emailAddress: Optional[EmailStr] = None
    phoneNumber: Optional[str] = None
    faxPhone: Optional[str] = None

class DiagnosisStatus(BaseModel):
    diagnosis: str  # e.g., "Edema", "Not Edema"
    is_acceptable: bool
    matched_keyword: Optional[str] = None
    snippet: Optional[str] = None

class PatientRegistrationPayload(BaseModel):
    firstName: Optional[str] = None
    lastName: Optional[str] = None
    psMRN: Optional[str] = None
    receivedDate: Optional[str] = None
    dob: Optional[str] = None
    gender: Optional[str] = None
    preferredLanguage: Optional[str] = None
    addressInformation: Address = Field(default_factory=Address)
    homePhone: Optional[str] = None
    mobilePhone: Optional[str] = None
    workPhone: Optional[str] = None
    email: Optional[EmailStr] = None
    allergies: Optional[str] = None
    emergencyContacts: List[EmergencyContact] = Field(default_factory=list)
    ictContacts: List[ICTContact] = Field(default_factory=list)
    insuranceInfo: List[InsuranceInfo] = Field(default_factory=list)  # Support multiple insurances (up to 4)
    diagnosisStatus: Optional[DiagnosisStatus] = None

class ExtractResult(BaseModel):
    job_id: str
    data: PatientRegistrationPayload
    field_confidence: dict
    needs_review: bool
    notes: Optional[str] = None
