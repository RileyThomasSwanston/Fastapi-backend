"""Tool definitions and execution for the Axiom Bot agent.

Each tool calls the Peak (Vapor) backend using the clinician's auth token.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import httpx

from app.core.config import settings

log = logging.getLogger(__name__)
SCHEDULE_DISPLAY_TZ = ZoneInfo("America/New_York")

# ---------------------------------------------------------------------------
# Tool schemas (Anthropic tool-use format)
# ---------------------------------------------------------------------------

TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "name": "search_patients",
        "description": (
            "Search for patients by name and optionally date of birth. "
            "Returns a list of matching patients with their basic info "
            "(id, name, DOB, MRN, Peak ID, status). "
            "Use this when a clinician asks to look up or find a patient."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Patient first name, last name, or full name.",
                },
                "dob": {
                    "type": "string",
                    "description": "Date of birth in YYYY-MM-DD format (optional).",
                },
            },
            "required": ["name"],
        },
    },
    {
        "name": "get_patient_detail",
        "description": (
            "Get comprehensive information about a specific patient by ID. "
            "Returns registration info, caregiver, ICT providers, insurance, "
            "and medical profile (medications, allergies, wounds, diagnoses). "
            "Use this after the user selects a patient from search results."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "patient_id": {
                    "type": "integer",
                    "description": "The patient's numeric ID.",
                },
            },
            "required": ["patient_id"],
        },
    },
    {
        "name": "get_today_schedule",
        "description": (
            "Get the clinician's scheduled visits for today or a specific date. "
            "Returns visits with patient name, address, visit time, visit type, "
            "and status. Use this when a clinician asks about their schedule."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "clinician_id": {
                    "type": "integer",
                    "description": "The clinician's numeric ID.",
                },
                "target_date": {
                    "type": "string",
                    "description": "Date in YYYY-MM-DD format. Defaults to today.",
                },
            },
            "required": ["clinician_id"],
        },
    },
    {
        "name": "get_my_tasks",
        "description": (
            "Get the clinician's task list. Returns tasks with name, status, "
            "due date, and assigned/created by info. "
            "Use this when a clinician asks about their tasks, to-dos, or action items."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "clinician_id": {
                    "type": "integer",
                    "description": "The clinician's numeric ID.",
                },
                "status": {
                    "type": "string",
                    "description": (
                        "Filter by task status (optional). "
                        "Common values: 'Pending', 'Completed', 'Verified'."
                    ),
                },
            },
            "required": ["clinician_id"],
        },
    },
    {
        "name": "get_past_due_notes",
        "description": (
            "Get the clinician's past due (overdue) documentation and notes. "
            "Returns overdue items with patient name, visit type, visit date, "
            "and days overdue. Use this when a clinician asks about overdue "
            "documentation, past due notes, or compliance items."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "clinician_id": {
                    "type": "integer",
                    "description": "The clinician's numeric ID.",
                },
            },
            "required": ["clinician_id"],
        },
    },
    {
        "name": "check_insurance_eligibility",
        "description": (
            "Check insurance eligibility/coverage for a patient. Looks up the "
            "patient's insurance details and verifies active coverage, copay, "
            "deductible, and plan dates via the Stedi eligibility service. "
            "Use this when a clinician asks to check or verify a patient's "
            "insurance eligibility or coverage status."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "patient_id": {
                    "type": "integer",
                    "description": "The patient's numeric ID.",
                },
            },
            "required": ["patient_id"],
        },
    },
    {
        "name": "get_daily_briefing",
        "description": (
            "Get a comprehensive daily briefing for the clinician. Fetches "
            "today's schedule, open tasks, and past due notes in one call. "
            "Use this when a clinician asks for a morning briefing, daily "
            "summary, or 'what do I have today' overview."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "clinician_id": {
                    "type": "integer",
                    "description": "The clinician's numeric ID.",
                },
                "target_date": {
                    "type": "string",
                    "description": "Date in YYYY-MM-DD format. Defaults to today.",
                },
            },
            "required": ["clinician_id"],
        },
    },
]


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------

_CLINICIAN_TOOLS = {
    "get_today_schedule",
    "get_my_tasks",
    "get_past_due_notes",
    "get_daily_briefing",
}

_TOOL_DISPATCH = {
    "search_patients": "_search_patients",
    "get_patient_detail": "_get_patient_detail",
    "get_today_schedule": "_get_today_schedule",
    "get_my_tasks": "_get_my_tasks",
    "get_past_due_notes": "_get_past_due_notes",
    "check_insurance_eligibility": "_check_insurance_eligibility",
    "get_daily_briefing": "_get_daily_briefing",
}


async def execute_tool(
    tool_name: str,
    tool_input: Dict[str, Any],
    *,
    auth_header: str,
    clinician_id: Optional[int] = None,
) -> str:
    """Run a tool by name and return the result as a JSON string."""
    try:
        if tool_name in _CLINICIAN_TOOLS:
            if clinician_id and "clinician_id" not in tool_input:
                tool_input["clinician_id"] = clinician_id
            if "clinician_id" not in tool_input:
                return json.dumps(
                    {
                        "error": (
                            "Missing clinician context. "
                            "Please sign in again or refresh and retry."
                        )
                    }
                )

        func_name = _TOOL_DISPATCH.get(tool_name)
        if not func_name:
            return json.dumps({"error": f"Unknown tool: {tool_name}"})

        func = globals()[func_name]
        return await func(tool_input, auth_header)
    except httpx.HTTPStatusError as exc:
        log.error("Tool %s HTTP error: %s", tool_name, exc)
        return json.dumps({"error": f"API returned {exc.response.status_code}"})
    except Exception as exc:
        log.error("Tool %s error: %s", tool_name, exc, exc_info=True)
        return json.dumps({"error": str(exc)})


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

_VAPOR = lambda: settings.PEAK_API_BASE.rstrip("/")


def _extract_person_name(person: Any) -> Optional[str]:
    """Extract a display name from a person-like dict."""
    if not isinstance(person, dict):
        return None
    first = person.get("firstName") or ""
    last = person.get("lastName") or ""
    name = f"{first} {last}".strip()
    return name or person.get("name") or person.get("fullName") or None


async def _search_patients(params: Dict[str, Any], auth: str) -> str:
    raw_name = str(params.get("name") or "").strip()
    if not raw_name:
        return json.dumps({"count": 0, "patients": [], "error": "Name is required"})

    dob = params.get("dob")

    def _normalize_name(name: str) -> str:
        # Remove leading/trailing quotes/punctuation, normalize spaces.
        cleaned = name.replace("“", "").replace("”", "").replace("`", "").replace("\"", "")
        cleaned = re.sub(r"[?!.;,]+$", "", cleaned.strip())
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned

    def _extract_patients(payload: Any) -> List[Dict[str, Any]]:
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict):
            # Handle several response shapes used across services.
            if isinstance(payload.get("items"), list):
                return payload["items"]
            if isinstance(payload.get("data"), list):
                return payload["data"]
            if isinstance(payload.get("payload"), list):
                return payload["payload"]
            nested_payload = payload.get("payload")
            if isinstance(nested_payload, dict):
                if isinstance(nested_payload.get("items"), list):
                    return nested_payload["items"]
                if isinstance(nested_payload.get("data"), list):
                    return nested_payload["data"]
        return []

    def _extract_status_name(raw_row: Dict[str, Any], patient_obj: Dict[str, Any]) -> Optional[str]:
        direct = raw_row.get("statusName")
        if isinstance(direct, str) and direct.strip():
            return direct.strip()

        row_status = raw_row.get("status")
        if isinstance(row_status, dict):
            row_name = row_status.get("name")
            if isinstance(row_name, str) and row_name.strip():
                return row_name.strip()

        nested_direct = patient_obj.get("statusName")
        if isinstance(nested_direct, str) and nested_direct.strip():
            return nested_direct.strip()

        nested_status = patient_obj.get("status")
        if isinstance(nested_status, dict):
            nested_name = nested_status.get("name")
            if isinstance(nested_name, str) and nested_name.strip():
                return nested_name.strip()

        return None

    clean_name = _normalize_name(raw_name)

    # Query fallbacks:
    # 1) raw model-provided name
    # 2) cleaned name
    # 3) first/last token (if full name was provided)
    candidate_names: List[str] = []
    for candidate in [raw_name, clean_name]:
        if candidate and candidate not in candidate_names:
            candidate_names.append(candidate)
    parts = clean_name.split(" ")
    if len(parts) >= 2:
        for token in [parts[0], parts[-1]]:
            token = token.strip()
            if token and token not in candidate_names:
                candidate_names.append(token)

    seen_ids: set[int] = set()
    merged: List[Dict[str, Any]] = []
    query_attempts: List[str] = []

    async with httpx.AsyncClient(timeout=60) as client:
        for name_value in candidate_names:
            qp: Dict[str, str] = {"name": name_value}
            if dob:
                qp["dob"] = str(dob)
            query_attempts.append(name_value)
            url = f"{_VAPOR()}/v1/patient/search"
            log.info("AxiomBot search request: GET %s params=%s", url, qp)
            resp = await client.get(
                url,
                params=qp,
                headers={"Authorization": auth},
            )
            log.info(
                "AxiomBot search response: status=%s body_len=%s body_preview=%.500s",
                resp.status_code,
                len(resp.content),
                resp.text[:500] if resp.text else "(empty)",
            )
            resp.raise_for_status()
            patients = _extract_patients(resp.json())

            for p in patients:
                if not isinstance(p, dict):
                    continue
                pt = p.get("patient", p) if isinstance(p, dict) else p
                if not isinstance(pt, dict):
                    continue
                pid = pt.get("id")
                if isinstance(pid, int):
                    if pid in seen_ids:
                        continue
                    seen_ids.add(pid)
                merged.append(
                    {
                        "id": pid,
                        "firstName": pt.get("firstName"),
                        "lastName": pt.get("lastName"),
                        "dob": pt.get("dob"),
                        "gender": pt.get("gender"),
                        "psMRN": pt.get("psMRN"),
                        "internalPeakNumber": pt.get("internalPeakNumber"),
                        "statusName": _extract_status_name(p, pt),
                    }
                )
            # Fast exit once we have matches.
            if merged:
                break

    log.info(
        "AxiomBot patient search: raw='%s' cleaned='%s' attempts=%s results=%s",
        raw_name,
        clean_name,
        query_attempts,
        len(merged),
    )
    return json.dumps(
        {
            "count": len(merged[:20]),
            "patients": merged[:20],
            "query_attempts": query_attempts,
        },
        default=str,
    )


async def _get_patient_detail(params: Dict[str, Any], auth: str) -> str:
    pid = params["patient_id"]
    base = _VAPOR()
    headers = {"Authorization": auth}

    endpoints = {
        "patient": f"{base}/v1/patient/{pid}",
        "ict": f"{base}/v1/patient/{pid}/ict",
        "medical_profile": f"{base}/v1/patient/{pid}/getPatientMedicalProfile",
        "chart": f"{base}/v1/patient/{pid}/getPatientChart",
        "insurances": f"{base}/v1/patient/{pid}/insurances",
    }

    async def _fetch(key: str, url: str) -> tuple[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                r = await client.get(url, headers=headers)
                r.raise_for_status()
                return key, r.json()
        except Exception as exc:
            log.warning("Failed to fetch %s for patient %s: %s", key, pid, exc)
            return key, None

    tasks = [_fetch(k, u) for k, u in endpoints.items()]
    responses = dict(await asyncio.gather(*tasks))

    return json.dumps(responses, default=str)


async def _get_today_schedule(params: Dict[str, Any], auth: str) -> str:
    cid = params["clinician_id"]
    target = params.get("target_date") or date.today().isoformat()

    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.get(
            f"{_VAPOR()}/v1/clinician/{cid}/getSchedule",
            params={"startDate": target, "endDate": target},
            headers={"Authorization": auth},
        )
        resp.raise_for_status()

    raw = resp.json()
    visits = raw if isinstance(raw, list) else raw.get("items", raw.get("data", []))

    def _parse_iso_datetime(raw_value: Any) -> Optional[datetime]:
        if not raw_value or not isinstance(raw_value, str):
            return None
        parsed = None
        try:
            parsed = datetime.fromisoformat(raw_value.replace("Z", "+00:00"))
        except ValueError:
            parsed = None
        if parsed is None:
            return None
        if parsed.tzinfo is None:
            # Legacy Vapor payloads can be naive; schedule pipeline treats them as UTC.
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed

    results = []
    for v in visits:
        visit_dt_raw = v.get("visitDateTime")
        visit_dt_utc = _parse_iso_datetime(visit_dt_raw)
        visit_dt_local = (
            visit_dt_utc.astimezone(SCHEDULE_DISPLAY_TZ) if visit_dt_utc else None
        )
        results.append({
            "id": v.get("id"),
            "visitDateTime": visit_dt_raw,
            "visitDateTimeUTC": visit_dt_utc.isoformat() if visit_dt_utc else None,
            "visitDateTimeLocal": (
                visit_dt_local.strftime("%Y-%m-%d %I:%M %p") if visit_dt_local else None
            ),
            "visitTimeLocal": (
                visit_dt_local.strftime("%I:%M %p").lstrip("0") if visit_dt_local else None
            ),
            "visitDateLocal": (
                visit_dt_local.strftime("%Y-%m-%d") if visit_dt_local else None
            ),
            "displayTimezone": "America/New_York",
            "scheduleType": v.get("scheduleType"),
            "visitType": v.get("visitType"),
            "title": v.get("title"),
            "description": v.get("description"),
            "status": v.get("status"),
            "driveTime": v.get("driveTime"),
            "patient": v.get("patient"),
            "clinician": v.get("clinician"),
            "auxiliarClinician": v.get("auxiliarClinician"),
        })

    return json.dumps(
        {"date": target, "count": len(results), "visits": results},
        default=str,
    )


# ---------------------------------------------------------------------------
# My Tasks
# ---------------------------------------------------------------------------

async def _get_my_tasks(params: Dict[str, Any], auth: str) -> str:
    cid = params["clinician_id"]
    body: Dict[str, Any] = {"targetClinicianID": cid}

    status_filter = params.get("status")
    if status_filter:
        body["status"] = status_filter

    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(
            f"{_VAPOR()}/v1/clinicianDashboard/my_task",
            params={"page": 0, "limitByPage": 50},
            json=body,
            headers={"Authorization": auth},
        )
        resp.raise_for_status()

    raw = resp.json()
    tasks = raw if isinstance(raw, list) else raw.get("items", raw.get("data", []))
    if isinstance(raw, dict) and not isinstance(tasks, list):
        tasks = []

    results = []
    for t in tasks:
        if not isinstance(t, dict):
            continue
        results.append({
            "id": t.get("id"),
            "name": t.get("name"),
            "status": t.get("status"),
            "dueDate": t.get("dueDate"),
            "description": t.get("description"),
            "createdBy": _extract_person_name(t.get("createdBy")),
            "completedBy": _extract_person_name(t.get("completedBy")),
            "verifiedBy": _extract_person_name(t.get("verifiedBy")),
        })

    return json.dumps(
        {"count": len(results), "tasks": results},
        default=str,
    )


# ---------------------------------------------------------------------------
# Past Due Notes
# ---------------------------------------------------------------------------

async def _get_past_due_notes(params: Dict[str, Any], auth: str) -> str:
    cid = params["clinician_id"]
    body: Dict[str, Any] = {"targetClinicianID": cid}

    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(
            f"{_VAPOR()}/v1/clinicianDashboard/patient_past_due",
            params={"page": 0, "limitByPage": 50},
            json=body,
            headers={"Authorization": auth},
        )
        resp.raise_for_status()

    raw = resp.json()
    notes = raw if isinstance(raw, list) else raw.get("items", raw.get("data", []))
    if isinstance(raw, dict) and not isinstance(notes, list):
        notes = []

    results = []
    for n in notes:
        if not isinstance(n, dict):
            continue
        patient = n.get("patient") or {}
        results.append({
            "id": n.get("id"),
            "patientId": patient.get("id") if isinstance(patient, dict) else None,
            "patientName": _extract_person_name(patient),
            "visitType": n.get("visitType") or n.get("scheduleType"),
            "visitDate": n.get("visitDate") or n.get("visitDateTime"),
            "daysOverdue": n.get("daysOverdue") or n.get("daysPastDue"),
            "status": n.get("status"),
            "documentationType": n.get("documentationType") or n.get("type"),
        })

    return json.dumps(
        {"count": len(results), "notes": results},
        default=str,
    )


# ---------------------------------------------------------------------------
# Insurance Eligibility Check
# ---------------------------------------------------------------------------

async def _check_insurance_eligibility(params: Dict[str, Any], auth: str) -> str:
    pid = params["patient_id"]
    base = _VAPOR()
    headers = {"Authorization": auth}

    async def _fetch(url: str) -> Optional[Any]:
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                r = await client.get(url, headers=headers)
                r.raise_for_status()
                return r.json()
        except Exception as exc:
            log.warning("Eligibility fetch failed for %s: %s", url, exc)
            return None

    patient_data, insurance_data = await asyncio.gather(
        _fetch(f"{base}/v1/patient/{pid}"),
        _fetch(f"{base}/v1/patient/{pid}/insurances"),
    )

    if not patient_data:
        return json.dumps({"error": "Could not retrieve patient information."})

    # Unwrap nested response shapes used by Vapor
    patient = patient_data
    if isinstance(patient_data, dict):
        patient = (
            patient_data.get("patient")
            or (patient_data.get("payload") or {}).get("patient")
            or patient_data.get("payload")
            or patient_data
        )
    if not isinstance(patient, dict):
        patient = {}

    first_name = patient.get("firstName", "")
    last_name = patient.get("lastName", "")
    dob = patient.get("dob", "")

    if not first_name or not last_name or not dob:
        return json.dumps({
            "error": "Patient is missing required information (name or DOB) for eligibility check."
        })

    # Extract insurance records
    insurances: list = []
    if isinstance(insurance_data, list):
        insurances = insurance_data
    elif isinstance(insurance_data, dict):
        for key in ("items", "data", "payload", "insurances"):
            candidate = insurance_data.get(key)
            if isinstance(candidate, list):
                insurances = candidate
                break
    if not insurances:
        return json.dumps({
            "error": "No insurance records found for this patient.",
            "patient": {"id": pid, "name": f"{first_name} {last_name}"},
        })

    ins = insurances[0] if insurances else {}
    if isinstance(ins, dict) and "insurance" in ins:
        ins = ins["insurance"]
    if not isinstance(ins, dict):
        ins = {}

    payer_name = (
        ins.get("insuranceName") or ins.get("name")
        or ins.get("payerName") or ins.get("companyName") or ""
    )
    member_id = (
        ins.get("memberId") or ins.get("memberID")
        or ins.get("subscriberId") or ins.get("policyNumber") or ""
    )

    if not payer_name:
        return json.dumps({
            "error": "Insurance record is missing the payer/insurance name.",
            "patient": {"id": pid, "name": f"{first_name} {last_name}"},
        })

    if not settings.STEDI_API_KEY:
        return json.dumps({
            "error": "Eligibility check service is not configured (STEDI_API_KEY missing).",
        })

    try:
        from app.stedi_client import (
            StediAPIError,
            check_eligibility as stedi_check,
            extract_error_messages,
            parse_coverage_status,
            parse_plan_dates,
            search_payer_id,
        )
        from app.utils.dates import normalize_to_yyyymmdd
    except ImportError as exc:
        log.error("Failed to import eligibility modules: %s", exc)
        return json.dumps({"error": "Eligibility check service is not available."})

    dob_yyyymmdd = normalize_to_yyyymmdd(dob)
    if not dob_yyyymmdd:
        return json.dumps({
            "error": f"Invalid patient DOB format: {dob}",
            "patient": {"id": pid, "name": f"{first_name} {last_name}"},
        })

    try:
        payer_id = await search_payer_id(payer_name)
    except StediAPIError as exc:
        return json.dumps({
            "error": f"Could not find payer '{payer_name}' in the eligibility system.",
            "details": {"status": exc.status},
        })
    except Exception as exc:
        return json.dumps({"error": f"Payer search failed: {exc}"})

    provider_npi = settings.STEDI_PROVIDER_NPI or settings.PROVIDER_NPI
    try:
        stedi_resp = await stedi_check(
            payer_id=payer_id,
            provider_org=settings.STEDI_PROVIDER_ORG,
            provider_npi=provider_npi,
            subscriber_first=first_name,
            subscriber_last=last_name,
            subscriber_dob=dob_yyyymmdd,
            member_id=member_id or None,
            patient_id=str(pid),
        )
    except StediAPIError as exc:
        return json.dumps({
            "error": "Eligibility check failed with the insurance provider.",
            "details": {"status": exc.status},
        })
    except Exception as exc:
        return json.dumps({"error": f"Eligibility check failed: {exc}"})

    coverage_status = parse_coverage_status(stedi_resp)
    effective_date, end_date = parse_plan_dates(stedi_resp)
    error_messages = extract_error_messages(stedi_resp)

    copay = None
    deductible = None
    benefits = stedi_resp.get("benefitsInformation")
    if isinstance(benefits, list):
        for item in benefits:
            if not isinstance(item, dict):
                continue
            code = str(item.get("code", "")).upper()
            svc_codes = {str(c).upper() for c in (item.get("serviceTypeCodes") or [])}
            if svc_codes and "30" not in svc_codes:
                continue
            try:
                amount = float(item["benefitAmount"])
            except (KeyError, ValueError, TypeError):
                continue
            if code == "B" and copay is None:
                copay = f"${amount:,.2f}"
            if code == "C" and deductible is None:
                deductible = f"${amount:,.2f}"

    plan_info = None
    plan_information = stedi_resp.get("planInformation")
    if isinstance(plan_information, dict):
        pn = plan_information.get("planDescription")
        gn = plan_information.get("groupNumber")
        plan_info = (
            f"{pn} (Group {gn})" if pn and gn
            else str(pn) if pn
            else f"Group {gn}" if gn
            else None
        )

    return json.dumps({
        "patient": {"id": pid, "name": f"{first_name} {last_name}", "dob": dob},
        "insurance": {
            "payerName": payer_name,
            "memberId": member_id,
            "payerIdUsed": payer_id,
        },
        "eligibility": {
            "coverageStatus": coverage_status,
            "effectiveDate": effective_date,
            "endDate": end_date,
            "copay": copay,
            "deductible": deductible,
            "planInfo": plan_info,
            "errorMessages": error_messages,
        },
    }, default=str)


# ---------------------------------------------------------------------------
# Daily Briefing (aggregates schedule + tasks + past due)
# ---------------------------------------------------------------------------

async def _get_daily_briefing(params: Dict[str, Any], auth: str) -> str:
    cid = params["clinician_id"]
    target = params.get("target_date") or date.today().isoformat()

    results = await asyncio.gather(
        _get_today_schedule({"clinician_id": cid, "target_date": target}, auth),
        _get_my_tasks({"clinician_id": cid}, auth),
        _get_past_due_notes({"clinician_id": cid}, auth),
        return_exceptions=True,
    )

    def _safe_parse(result: Any) -> Dict[str, Any]:
        if isinstance(result, BaseException):
            return {"error": str(result)}
        try:
            return json.loads(result) if isinstance(result, str) else {}
        except Exception:
            return {"error": "Failed to parse result"}

    return json.dumps({
        "date": target,
        "schedule": _safe_parse(results[0]),
        "tasks": _safe_parse(results[1]),
        "pastDueNotes": _safe_parse(results[2]),
    }, default=str)
