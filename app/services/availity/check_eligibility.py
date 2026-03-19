from __future__ import annotations
from datetime import date
from typing import Any, Dict, Optional, Tuple, List
import httpx

from app.core.config import settings
from .auth import get_availity_token

def _build_coverages_form(
    *, payer_id: str, provider_npi: str, member_id: str,
    patient_first: str, patient_last: str, patient_dob: str,
    patient_gender: str, subscriber_relationship: str,
    as_of: Optional[str] = None, service_type: str = "30",
    patient_state: Optional[str] = None, group_number: Optional[str] = None,
) -> Dict[str, str]:
    form = {
        "payerId": payer_id,
        "providerNpi": provider_npi,
        "memberId": member_id,
        "patientFirstName": patient_first,
        "patientLastName": patient_last,
        "patientBirthDate": patient_dob,
        "patientGender": patient_gender,
        "subscriberRelationship": subscriber_relationship,
        "serviceType": service_type,
        "asOfDate": as_of or date.today().isoformat(),
    }
    if patient_state:
        form["patientState"] = patient_state
    if group_number:
        form["groupNumber"] = group_number
    return form

async def _post_coverages(form: Dict[str, str]) -> Dict[str, Any]:
    url = f"https://api.availity.com/availity/v1/coverages"
    token = await get_availity_token()
    
    print("Availity token", token)
    print("FORM SENT TO AVAILITY:", form)

    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.post(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data=form,
        )
        if r.status_code == 401:
            token = await get_availity_token()
            r = await client.post(
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                data=form,
            )
        r.raise_for_status()
        return r.json()

def _extract_dates(plan: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    eff = plan.get("effectiveDate") or plan.get("planEffectiveDate")
    term = plan.get("terminationDate") or plan.get("planTerminationDate")
    dates = plan.get("dates") or {}
    if not eff:
        eff = dates.get("effectiveDate") or dates.get("effective") or dates.get("fromDate")
    if not term:
        term = dates.get("terminationDate") or dates.get("termination") or dates.get("endDate") or dates.get("thruDate")
    return eff, term

def _extract_money(benefit: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    amounts = benefit.get("amounts") or {}
    for key in ("coPayment", "copay", "coPay"):
        if amounts.get(key) is not None:
            out["copay"] = amounts[key]
    for key in ("coInsurance", "coinsurance"):
        if amounts.get(key) is not None:
            out["coinsurance"] = amounts[key]
    for key in ("deductibles", "deductible"):
        if amounts.get(key) is not None:
            out["deductible"] = amounts[key]
    for key in ("outOfPocket", "oop"):
        if amounts.get(key) is not None:
            out["outOfPocket"] = amounts[key]
    return out

def _parse_coverages_response(payload: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "raw": payload,
        "transactionId": payload.get("id"),
        "asOfDate": payload.get("asOfDate"),
        "payer": payload.get("payer"),
        "subscriber": payload.get("subscriber"),
        "patient": payload.get("patient"),
    }
    plans: List[Dict[str, Any]] = payload.get("plans") or []
    plan = None
    for p in plans:
        if (p.get("status") or "").lower().startswith("active"):
            plan = p
            break
    plan = plan or (plans[0] if plans else {})
    out["planStatus"] = plan.get("status")
    out["groupNumber"] = plan.get("groupNumber")
    out["plan"] = plan  # Include full plan object for parsing
    eff, term = _extract_dates(plan)
    out["effectiveDate"] = eff
    out["terminationDate"] = term
    benefits_summary = []
    for b in plan.get("benefits") or []:
        amounts = _extract_money(b)
        if amounts:
            benefits_summary.append({"name": b.get("name"), **amounts})
    out["benefitsSummary"] = benefits_summary
    return out

async def check_eligibility(
    *, payer_id: Optional[str] = None, insurance_name: Optional[str] = None,
    member_id: str, subscriber_relationship: str, patient_first: str, patient_last: str,
    patient_dob: str, patient_gender: str, patient_state: Optional[str] = None,
    group_number: Optional[str] = None, provider_npi: str="1912456799", service_type: str = "30", as_of: Optional[str] = None,
) -> Dict[str, Any]:
    form = _build_coverages_form(
        payer_id=payer_id, provider_npi=provider_npi, member_id=member_id,
        patient_first=patient_first, patient_last=patient_last, patient_dob=patient_dob,
        patient_gender=patient_gender, subscriber_relationship=subscriber_relationship,
        as_of=as_of, service_type=service_type, patient_state=patient_state, group_number=group_number,
    )
    payload = await _post_coverages(form)
    return _parse_coverages_response(payload)
