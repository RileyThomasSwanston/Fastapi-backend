from datetime import date
from app.services.availity.edi270_helpers import (
    build_coverages_form, build_coverage_form, rel_code, gender_code
)

# -----Functions-----

def test_rel_code():
    assert rel_code("self") == "18"
    assert rel_code("spouse") == "01"
    assert rel_code("child") == "19"
    assert rel_code("employee") == "20"
    assert rel_code("unknown") == "G8"
    assert rel_code(None) == "G8"

def test_gender_code():
    assert gender_code("male") == "M"
    assert gender_code("M") == "M"
    assert gender_code("female") == "F"
    assert gender_code("F") == "F"
    assert gender_code("x") == "U"
    assert gender_code(None) == "U"

def _sample_row():
    return {
        "payer_id": "PAYERX",
        "member_id": "M123",
        "first_name": "Jane",
        "last_name": "Doe",
        "dob": date(1990, 5, 4),
        "patientGenderCode": "F",
        "subscriberRelationshipCode": "18",
    }

def test_build_coverages_form_shape_and_values():
    row = _sample_row()
    out = build_coverages_form(row, provider_npi="9999999999", patient_state="FL", service_type="30")
    assert out == {
        "payer_id": "PAYERX",
        "member_id": "M123",
        "subscriber_relationship": "18",
        "patient_first": "Jane",
        "patient_last": "Doe",
        "patient_dob": "1990-05-04",
        "patient_gender": "F",
        "patient_state": "FL",
        "provider_npi": "9999999999",
        "service_type": "30",
    }

def test_build_coverage_form_alias_matches():
    row = _sample_row()
    a = build_coverages_form(row, provider_npi="1")
    b = build_coverage_form(row, provider_npi="1")
    assert a == b
