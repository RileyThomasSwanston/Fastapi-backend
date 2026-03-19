from typing import List, Dict, Any

import anyio
from functools import partial

import httpx

from app.api.routes.callflow import list_sessions
from app.schemas.patient import PatientSearchParams
from app.core.config import settings
from app.services.availity.patient_search import query_patients_for_270
from app.services.availity.edi270_helpers import build_coverages_form
from app.services.availity.check_eligibility import check_eligibility

def list_history() -> Any:
    return list_sessions()

def make_call(number: str) -> str:
    if not number.startswith("+"):
        raise ValueError("Number must be in E.164 format, starting with '+'")

    base_url = (settings.PUBLIC_BASE_URL or "").rstrip("/")
    url = f"{base_url}/test-call" if base_url else "https://qa-python-axiom-cms-server-b6ed00531ab8.herokuapp.com/test-call"

    with httpx.Client(timeout=10.0) as client:
        resp = client.post(url, params={"to": number})
        resp.raise_for_status()
    return f"Call initiated to {number}"

def finish_call(topic: str) -> str:
    """Prompt-only tool: describe how to finish a call."""
    return "Lookup welcome-call logs, count unfinished calls, and call them one by one."

async def patient_insurance_info(params: PatientSearchParams) -> Dict[str, Any]:
    """Search patient + insurance and (optionally) run eligibility via Availity."""
    if not any([params.patient_id, params.name, params.dob, params.member_id, params.insurance_id, params.insurance_name]):
        return {"error": "Provide at least one search key: patient_id | name | dob | member_id | insurance_id | insurance_name"}
    args = params.model_dump()
    rows: List[Dict[str, Any]] = await anyio.to_thread.run_sync(partial(query_patients_for_270, **args))
    if not rows:
        return {"error": "Patient/policy not found"}
    form = build_coverages_form(rows[0], provider_npi=settings.PROVIDER_NPI)
    eligibility = await check_eligibility(**form)
    return {"search": rows, "eligibility": eligibility}
