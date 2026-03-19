"""Field definitions and conversational ordering for the welcome call bot.

Aligned with the Optimized AI Agent Welcome Call Script (Revised).
Phases: Opening → Critical Screening → Contact Verification → Insurance & PCP
        → Home Care Logistics → Referral Source → Appointment → Program Overview → Closing
"""
from __future__ import annotations

from typing import List, Dict, Any


# ---------------------------------------------------------------------------
# Phase 1 – OPENING
# ---------------------------------------------------------------------------
OPENING_FIELDS: List[Dict[str, Any]] = [
    {
        "slug": "isGoodTime",
        "label": "Is now a good time?",
        "prompt": "Is now a good time to talk?",
        "type": "boolean",
        "phase": "opening",
    },
    {
        "slug": "callbackPreference",
        "label": "Callback preference",
        "prompt": "What day and time works better for you?",
        "type": "text",
        "phase": "opening",
        "condition": {"field": "isGoodTime", "equals": False},
    },
]

# ---------------------------------------------------------------------------
# Phase 2 – INTAKE CONTEXT (legacy UI coverage fields)
# ---------------------------------------------------------------------------
INTAKE_FIELDS: List[Dict[str, Any]] = [
    {
        "slug": "referredHospitalType",
        "label": "Referral type",
        "prompt": "Before we continue, can you confirm the type of referral source?",
        "type": "text",
        "phase": "intake",
    },
    {
        "slug": "haveHeardOfLymphedema",
        "label": "Heard of lymphedema",
        "prompt": "Have you heard of lymphedema before?",
        "type": "boolean",
        "phase": "intake",
    },
    {
        "slug": "liveAlone",
        "label": "Lives alone",
        "prompt": "Do you live alone?",
        "type": "boolean",
        "phase": "intake",
    },
    {
        "slug": "liveWithWho",
        "label": "Lives with",
        "prompt": "Who do you live with?",
        "type": "text",
        "phase": "intake",
        "condition": {"field": "liveAlone", "equals": False},
    },
]

# ---------------------------------------------------------------------------
# Phase 3 – CRITICAL SCREENING  (moved up front to avoid wasting time)
# ---------------------------------------------------------------------------
SCREENING_FIELDS: List[Dict[str, Any]] = [
    {
        "slug": "isHavingHospiceCare",
        "label": "Hospice status",
        "prompt": "Are you currently receiving hospice care?",
        "type": "boolean",
        "phase": "screening",
        "end_call_if": True,
        "end_call_message": (
            "I understand. Unfortunately, we're unable to provide services "
            "while you're in hospice care. Please let us know if your "
            "situation changes."
        ),
    },
    {
        "slug": "isReceivingHomeHealth",
        "label": "Home health services",
        "prompt": "Are you currently receiving any home health services from another provider?",
        "type": "boolean",
        "phase": "screening",
    },
    {
        "slug": "homeHealthServiceType",
        "label": "Home health service type",
        "prompt": "Can you tell me what type of services you're receiving?",
        "type": "text",
        "phase": "screening",
        "condition": {"field": "isReceivingHomeHealth", "equals": True},
    },
    {
        "slug": "hasMedicarePrimary",
        "label": "Medicare as primary insurance",
        "prompt": "Do you have Medicare as your primary insurance?",
        "type": "boolean",
        "phase": "screening",
        "condition": {"field": "isReceivingHomeHealth", "equals": True},
        "end_call_if": True,
        "end_call_message": (
            "I understand. Unfortunately, Medicare guidelines prevent us from "
            "providing lymphedema therapy while you're actively receiving other "
            "home health services. Once those services are completed, we'd be "
            "happy to work with you. Please contact us when your current home "
            "health episode ends."
        ),
    },
    {
        "slug": "haveHistoryOfSwelling",
        "label": "History of swelling",
        "prompt": "Do you have a history of swelling?",
        "type": "boolean",
        "phase": "screening",
    },
    {
        "slug": "haveSwellingNow",
        "label": "Current swelling",
        "prompt": "Are you currently experiencing any swelling?",
        "type": "boolean",
        "phase": "screening",
    },
    {
        "slug": "whereIsYourSwellingLocated",
        "label": "Swelling location",
        "prompt": (
            "Can you confirm the areas where you have swelling? Is it in your "
            "upper extremities — that's your arms or hands — or your lower "
            "extremities — your legs or feet?"
        ),
        "type": "list",
        "phase": "screening",
        "condition": {"field": "haveSwellingNow", "equals": True},
        "note": (
            "Capture with proper anatomical terminology: Upper Extremity "
            "(right arm, left arm, right hand, left hand, or bilateral), "
            "Lower Extremity (right leg, left leg, right foot, left foot, or bilateral), "
            "Trunk/Torso/Other (chest, abdomen, back). Follow up for specificity "
            "and confirm using medical terms."
        ),
    },
    {
        "slug": "hasOpenWounds",
        "label": "Open wounds / ulcers / blisters",
        "prompt": (
            "Do you have any open wounds, ulcers, or blisters in the "
            "affected extremities right now?"
        ),
        "type": "boolean",
        "phase": "screening",
        "condition": {"field": "haveSwellingNow", "equals": True},
        "flag_if": True,
        "flag_reason": "clinical_review_before_first_appointment",
    },
    {
        "slug": "openWoundsLocation",
        "label": "Wounds location / extremity",
        "prompt": "Can you tell me which extremity — right or left?",
        "type": "text",
        "phase": "screening",
        "condition": {"field": "hasOpenWounds", "equals": True},
    },
]

# ---------------------------------------------------------------------------
# Phase 4 – CONTACT VERIFICATION
# ---------------------------------------------------------------------------
CONTACT_FIELDS: List[Dict[str, Any]] = [
    {
        "slug": "isAddressConfirmed",
        "label": "Address confirmed",
        "prompt": "I have your address as [address_on_file]. Is that correct?",
        "type": "boolean",
        "phase": "contact",
        "uses_metadata": "addressOnFile",
    },
    {
        "slug": "updatedAddress",
        "label": "Updated address",
        "prompt": "What's your current address?",
        "type": "text",
        "phase": "contact",
        "condition": {"field": "isAddressConfirmed", "equals": False},
    },
    {
        "slug": "isPhoneConfirmed",
        "label": "Phone confirmed",
        "prompt": "And [phone_on_file] — is this the best number to reach you?",
        "type": "boolean",
        "phase": "contact",
        "uses_metadata": "phoneOnFile",
    },
    {
        "slug": "updatedPhone",
        "label": "Updated phone",
        "prompt": "What's the best number to reach you?",
        "type": "text",
        "phase": "contact",
        "condition": {"field": "isPhoneConfirmed", "equals": False},
    },
    {
        "slug": "communicationPreference",
        "label": "Communication preference",
        "prompt": "How do you prefer we contact you — phone calls, text messages, or email?",
        "type": "text",
        "phase": "contact",
        "choices": ["phone", "text", "email"],
    },
    {
        "slug": "hasEmergencyContact",
        "label": "Emergency contact provided",
        "prompt": "Who should we contact if we can't reach you — a family member or caregiver perhaps?",
        "type": "boolean",
        "phase": "contact",
    },
    {
        "slug": "emergencyContactName",
        "label": "Emergency contact name",
        "prompt": "What's their name?",
        "type": "text",
        "phase": "contact",
        "condition": {"field": "hasEmergencyContact", "equals": True},
    },
    {
        "slug": "emergencyContactPhone",
        "label": "Emergency contact phone",
        "prompt": "And their phone number?",
        "type": "text",
        "phase": "contact",
        "condition": {"field": "hasEmergencyContact", "equals": True},
    },
]

# ---------------------------------------------------------------------------
# Phase 5 – INSURANCE & PCP
# ---------------------------------------------------------------------------
INSURANCE_PCP_FIELDS: List[Dict[str, Any]] = [
    {
        "slug": "isConfirmedInsurance",
        "label": "Insurance confirmed",
        "prompt": (
            "Now for insurance — I show [insurance_company], policy number "
            "[policy_number]. Is that still your current coverage?"
        ),
        "type": "boolean",
        "phase": "insurance_pcp",
        "uses_metadata": "insurance",
    },
    {
        "slug": "updatedInsurance",
        "label": "Updated insurance information",
        "prompt": "What insurance do you have now?",
        "type": "text",
        "phase": "insurance_pcp",
        "condition": {"field": "isConfirmedInsurance", "equals": False},
    },
    {
        "slug": "isConfirmedPcp",
        "label": "PCP confirmed",
        "prompt": "Who is your primary care physician?",
        "type": "boolean",
        "phase": "insurance_pcp",
        "uses_metadata": "pcpName",
    },
    {
        "slug": "pcpName",
        "label": "PCP name",
        "prompt": "What's the name of your primary care doctor?",
        "type": "text",
        "phase": "insurance_pcp",
    },
    {
        "slug": "pcpPractice",
        "label": "PCP practice",
        "prompt": "And what practice or office are they with?",
        "type": "text",
        "phase": "insurance_pcp",
    },
]

# ---------------------------------------------------------------------------
# Phase 6 – HOME CARE LOGISTICS
# ---------------------------------------------------------------------------
HOME_CARE_FIELDS: List[Dict[str, Any]] = [
    {
        "slug": "isComfortableWithHomeVisit",
        "label": "Comfortable with home visit",
        "prompt": "Are you comfortable with having a therapist visit your home?",
        "type": "boolean",
        "phase": "home_care",
        "flag_if": False,
        "flag_reason": "care_coordinator_callback_comfort",
    },
    {
        "slug": "hasPets",
        "label": "Pets",
        "prompt": "Do you have any pets we should know about?",
        "type": "text",
        "phase": "home_care",
    },
    {
        "slug": "accessInstructions",
        "label": "Access instructions",
        "prompt": (
            "Do we need a gate code or any special access instructions? "
            "Anything else helpful — like stairs, parking, or where to enter?"
        ),
        "type": "text",
        "phase": "home_care",
    },
    {
        "slug": "clinicianGenderPreference",
        "label": "Clinician gender preference",
        "prompt": "Do you prefer a male or female therapist, or no preference?",
        "type": "text",
        "phase": "home_care",
        "choices": ["male", "female", "no_preference"],
    },
]

# ---------------------------------------------------------------------------
# Phase 7 – REFERRAL SOURCE
# ---------------------------------------------------------------------------
REFERRAL_FIELDS: List[Dict[str, Any]] = [
    {
        "slug": "referralSourceConfirmed",
        "label": "Referral source confirmed",
        "prompt": "Quick question — who referred you to us? I show [referral_source].",
        "type": "boolean",
        "phase": "referral",
        "uses_metadata": "referralSource",
    },
    {
        "slug": "referringPhysician",
        "label": "Referring physician",
        "prompt": "Who is the physician or clinician that referred you?",
        "type": "text",
        "phase": "referral",
    },
    {
        "slug": "referringPhysicianGroup",
        "label": "Referring physician group",
        "prompt": "And what medical group or practice are they with?",
        "type": "text",
        "phase": "referral",
    },
]

# ---------------------------------------------------------------------------
# Phase 8 – APPOINTMENT CONFIRMATION  (conditional on appointment data)
# ---------------------------------------------------------------------------
APPOINTMENT_FIELDS: List[Dict[str, Any]] = [
    {
        "slug": "isAppointmentConfirmed",
        "label": "Appointment confirmed",
        "prompt": (
            "You're scheduled for your first assessment on [appointment_date] "
            "with a treatment window between [appointment_start] and "
            "[appointment_end]. [clinician_name] will be your treating therapist. "
            "Does that day work for you?"
        ),
        "type": "boolean",
        "phase": "appointment",
        "uses_metadata": "appointment",
    },
    {
        "slug": "appointmentReschedulePreference",
        "label": "Reschedule preference",
        "prompt": "No problem. What days work best for you?",
        "type": "text",
        "phase": "appointment",
        "condition": {"field": "isAppointmentConfirmed", "equals": False},
    },
]

# ---------------------------------------------------------------------------
# Phase 9 – PROGRAM OVERVIEW  &  Phase 10 – CLOSING
# ---------------------------------------------------------------------------
CLOSING_FIELDS: List[Dict[str, Any]] = [
    {
        "slug": "isInformedAboutProgram",
        "label": "Program overview given",
        "prompt": (
            "Before we wrap up, let me briefly explain what we do. AxiomHealth "
            "specializes in lymphedema therapy — we provide comprehensive "
            "treatment in your home to help manage your condition. Our licensed "
            "therapists will work with you on manual lymphatic drainage, "
            "compression therapy, therapeutic exercise, and patient education "
            "tailored to your needs. We coordinate directly with your physician "
            "and insurance."
        ),
        "type": "boolean",
        "phase": "program_overview",
        "auto_set": True,
    },
    {
        "slug": "isConfirmedPatientDemographics",
        "label": "Demographics verified during call",
        "prompt": "",
        "type": "boolean",
        "phase": "closing",
        "auto_set": True,
    },
    {
        "slug": "isInformedOnNextSteps",
        "label": "Informed on next steps / closing",
        "prompt": (
            "That's everything I need today. If anything changes before your "
            "appointment, call us at [company_phone]. Do you have any questions "
            "for me?"
        ),
        "type": "boolean",
        "phase": "closing",
        "uses_metadata": "companyPhone",
    },
    {
        "slug": "patientQuestions",
        "label": "Patient questions",
        "prompt": "",
        "type": "text",
        "phase": "closing",
    },
]


# ---------------------------------------------------------------------------
# Combined ordered list of ALL fields
# ---------------------------------------------------------------------------
WELCOME_CALL_FIELDS: List[Dict[str, Any]] = (
    OPENING_FIELDS
    + INTAKE_FIELDS
    + SCREENING_FIELDS
    + CONTACT_FIELDS
    + INSURANCE_PCP_FIELDS
    + HOME_CARE_FIELDS
    + REFERRAL_FIELDS
    + APPOINTMENT_FIELDS
    + CLOSING_FIELDS
)

FIELD_ORDER: List[str] = [field["slug"] for field in WELCOME_CALL_FIELDS]

PHASE_ORDER: List[str] = [
    "opening",
    "intake",
    "screening",
    "contact",
    "insurance_pcp",
    "home_care",
    "referral",
    "appointment",
    "program_overview",
    "closing",
]

# Fields whose legacy form counterparts should stay in sync
LEGACY_FORM_FIELDS = {
    "referredHospitalType",
    "haveHeardOfLymphedema",
    "liveAlone",
    "liveWithWho",
    "isHavingHospiceCare",
    "haveHistoryOfSwelling",
    "haveSwellingNow",
    "whereIsYourSwellingLocated",
    "referringPhysician",
    "referringPhysicianGroup",
    "isInformedAboutProgram",
    "isConfirmedPatientDemographics",
    "isConfirmedPcp",
    "isConfirmedInsurance",
    "isInformedOnNextSteps",
}


def initial_pending_fields(prefilled: Dict[str, Any]) -> List[str]:
    """Return ordered list of field slugs that still need answers."""
    pending: List[str] = []
    for slug in FIELD_ORDER:
        value = prefilled.get(slug)
        if value in (None, "", [], {}):
            pending.append(slug)
    return pending


def get_field_meta(slug: str) -> Dict[str, Any]:
    """Retrieve the metadata dict for a single field."""
    for field in WELCOME_CALL_FIELDS:
        if field["slug"] == slug:
            return field
    return {}
