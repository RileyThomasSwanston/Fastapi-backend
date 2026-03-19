from app.services.fax_PDF.diagnosis import detect_diagnosis
from app.services.fax_PDF.schema import DiagnosisStatus, PatientRegistrationPayload


def test_detects_lymphedema_case_insensitive():
    status = detect_diagnosis("The patient history indicates Lymphedema in lower limbs.")
    assert status.is_acceptable is True
    assert status.diagnosis == "Lymphedema"
    assert "Lymphedema" in status.matched_keyword


def test_detects_edema_when_present():
    status = detect_diagnosis("Assessment: pitting edema noted bilaterally.")
    assert status.is_acceptable is True
    assert status.diagnosis == "Edema"


def test_flags_not_edema_when_missing():
    status = detect_diagnosis("Diagnosis: cellulitis, patient denies swelling.")
    assert status.is_acceptable is False
    assert status.diagnosis == "Not Edema"


def test_patient_payload_includes_diagnosis_status():
    status = DiagnosisStatus(diagnosis="Edema", is_acceptable=True)
    payload = PatientRegistrationPayload(
        firstName="Test",
        lastName="Patient",
        diagnosisStatus=status,
    )
    assert payload.diagnosisStatus is not None
    assert payload.diagnosisStatus.is_acceptable is True

