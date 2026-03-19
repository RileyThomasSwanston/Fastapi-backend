from typing import Optional, Dict, Any

# Relationship code mapping for 270
_REL_TO_270 = {"self": "18", "spouse": "01", "child": "19", "employee": "20"}

def rel_code(x: Optional[str]) -> str:
    """
    Map a free-text relationship into 270 code.
    Unknowns default to G8.
    """
    return _REL_TO_270.get((x or "").strip().lower(), "G8")

def gender_code(x: Optional[str]) -> str:
    """
    Map a free-text gender into ANSI code.
    Unknowns default to U.
    """
    g = (x or "").strip().lower()
    return {"m": "M", "male": "M", "f": "F", "female": "F"}.get(g, "U")

def build_coverages_form(
    row: Dict[str, Any],
    *,
    provider_npi: str,
    patient_state: str = "FL",
    service_type: str = "30",
) -> Dict[str, str]:
    """
    Normalize a single coverage row into the shape expected by check_eligibility().

    Required keys in `row` (as produced by query_patients_for_270):
      - payer_id
      - member_id
      - subscriberRelationshipCode
      - first_name
      - last_name
      - dob (date)
      - patientGenderCode
    """
    return {
        "payer_id": row["payer_id"],
        "member_id": row["member_id"],
        "subscriber_relationship": row["subscriberRelationshipCode"],
        "patient_first": row["first_name"],
        "patient_last": row["last_name"],
        "patient_dob": row["dob"].isoformat(),
        "patient_gender": row["patientGenderCode"],
        "patient_state": patient_state,
        "provider_npi": provider_npi,
        "service_type": service_type,
    }

# ---- Backward-compat alias to avoid breaking older imports/call-sites ----
def build_coverage_form(*args, **kwargs) -> Dict[str, str]:
    return build_coverages_form(*args, **kwargs)
