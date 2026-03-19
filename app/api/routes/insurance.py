from __future__ import annotations

import asyncio
import logging
import re
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from uuid import uuid4

from fastapi import APIRouter, HTTPException

from app.core.config import settings
from app.schemas.insurance import (
    BatchEligibilityItemStatus,
    BatchEligibilityStatusResponse,
    PayerNameResolveRequest,
    PayerNameResolveResponse,
    PayerNameResolvedItem,
    BatchEligibilitySubmitRequest,
    BatchEligibilitySubmitResponse,
    EligibilityResultSummary,
    EligibilityCheckRequest,
    EligibilityCheckResponse,
)
from app.stedi_client import (
    StediAPIError,
    check_eligibility,
    extract_error_messages,
    get_batch_eligibility_items,
    poll_batch_eligibility,
    parse_coverage_status,
    parse_plan_dates,
    resolve_payer_name_from_id,
    search_payer_id,
    submit_batch_eligibility,
)
from app.utils.dates import normalize_to_yyyymmdd


router = APIRouter(prefix="/insurance", tags=["insurance"])
logger = logging.getLogger(__name__)
_batch_store: Dict[str, Dict[str, Any]] = {}


def _safe_float(v: Any) -> Optional[float]:
    try:
        return float(v)
    except Exception:
        return None


def _format_currency(value: Optional[float]) -> Optional[str]:
    if value is None:
        return None
    return f"${value:,.2f}"


def _sanitize_stedi_batch_name(name: Optional[str], batch_id: str) -> str:
    raw = str(name or "").strip()
    if not raw:
        return f"eligibility-batch-{batch_id}"

    safe = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw)
    safe = re.sub(r"-{2,}", "-", safe).strip("-_")
    if not safe:
        safe = f"eligibility-batch-{batch_id}"
    return safe[:100]


def _extract_copay_and_deductible(stedi_resp: Dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    copay_value: Optional[float] = None
    deductible_remaining_value: Optional[float] = None
    deductible_total_value: Optional[float] = None
    benefits = stedi_resp.get("benefitsInformation")
    if not isinstance(benefits, list):
        return None, None

    for item in benefits:
        if not isinstance(item, dict):
            continue
        info = str(item.get("code", "")).upper()
        service_codes = {str(c).upper() for c in (item.get("serviceTypeCodes") or [])}
        if service_codes and "30" not in service_codes:
            continue
        amount = _safe_float(item.get("benefitAmount"))
        if amount is None:
            continue
        if info == "B" and copay_value is None:
            copay_value = amount
        if info == "C":
            time_qualifier = str(item.get("timeQualifierCode") or "").upper()
            if time_qualifier == "29":
                if deductible_remaining_value is None:
                    deductible_remaining_value = amount
            elif deductible_total_value is None:
                deductible_total_value = amount
        if copay_value is not None and (
            deductible_remaining_value is not None or deductible_total_value is not None
        ):
            break

    deductible_value = (
        deductible_remaining_value
        if deductible_remaining_value is not None
        else deductible_total_value
    )
    return _format_currency(copay_value), _format_currency(deductible_value)


def _extract_plan_info(stedi_resp: Dict[str, Any]) -> Optional[str]:
    plan_name: Optional[str] = None
    group_number: Optional[str] = None

    plan_information = stedi_resp.get("planInformation")
    if isinstance(plan_information, dict):
        plan_name = plan_name or plan_information.get("planDescription")
        group_number = group_number or plan_information.get("groupNumber")
    elif isinstance(plan_information, list):
        for candidate in plan_information:
            if not isinstance(candidate, dict):
                continue
            plan_name = plan_name or candidate.get("planDescription")
            group_number = group_number or candidate.get("groupNumber")
            if plan_name and group_number:
                break

    if not plan_name or not group_number:
        subscriber = stedi_resp.get("subscriber")
        if isinstance(subscriber, dict):
            plan_name = plan_name or subscriber.get("planDescription")
            group_number = group_number or subscriber.get("groupNumber")

    if not plan_name or not group_number:
        benefits = stedi_resp.get("benefitsInformation")
        if isinstance(benefits, list):
            for item in benefits:
                if not isinstance(item, dict):
                    continue
                addl = item.get("benefitsAdditionalInformation")
                if isinstance(addl, list):
                    for entry in addl:
                        if not isinstance(entry, dict):
                            continue
                        plan_name = plan_name or entry.get("planDescription")
                        group_number = group_number or entry.get("groupNumber")
                        if plan_name and group_number:
                            break
                elif isinstance(addl, dict):
                    plan_name = plan_name or addl.get("planDescription")
                    group_number = group_number or addl.get("groupNumber")
                if plan_name and group_number:
                    break

    if plan_name and group_number:
        return f"{plan_name} (Group {group_number})"
    if plan_name:
        return str(plan_name)
    if group_number:
        return f"Group {group_number}"
    return None


def _extract_plan_info_details(stedi_resp: Dict[str, Any]) -> List[Dict[str, Any]]:
    details: List[Dict[str, Any]] = []
    plan_information = stedi_resp.get("planInformation")
    candidates: List[Dict[str, Any]] = []

    if isinstance(plan_information, dict):
        candidates = [plan_information]
    elif isinstance(plan_information, list):
        candidates = [item for item in plan_information if isinstance(item, dict)]

    for item in candidates:
        detail: Dict[str, Any] = {}
        for key in (
            "planName",
            "planDescription",
            "insuranceType",
            "insuranceTypeCode",
            "groupNumber",
            "groupDescription",
            "planBegin",
            "planEnd",
        ):
            value = item.get(key)
            if value not in (None, ""):
                detail[key] = value
        if detail:
            details.append(detail)

    if details:
        return details

    subscriber = stedi_resp.get("subscriber")
    if isinstance(subscriber, dict):
        fallback: Dict[str, Any] = {}
        for key in (
            "planName",
            "planDescription",
            "insuranceType",
            "insuranceTypeCode",
            "groupNumber",
            "groupDescription",
        ):
            value = subscriber.get(key)
            if value not in (None, ""):
                fallback[key] = value
        if fallback:
            return [fallback]

    return []


def _extract_copay_details(stedi_resp: Dict[str, Any]) -> List[Dict[str, Any]]:
    benefits = stedi_resp.get("benefitsInformation")
    if not isinstance(benefits, list):
        return []

    details: List[Dict[str, Any]] = []
    for item in benefits:
        if not isinstance(item, dict):
            continue

        code = str(item.get("code") or "").upper()
        name = str(item.get("name") or "").strip()
        if code != "B" and "co-pay" not in name.lower() and "copay" not in name.lower():
            continue

        detail: Dict[str, Any] = {}
        for key in (
            "name",
            "serviceTypes",
            "serviceTypeCodes",
            "benefitAmount",
            "benefitPercent",
            "coverageLevel",
            "timeQualifier",
            "timeQualifierCode",
            "inPlanNetworkIndicator",
            "inPlanNetworkIndicatorCode",
            "insuranceType",
            "insuranceTypeCode",
            "additionalInformation",
            "benefitsAdditionalInformation",
            "code",
        ):
            value = item.get(key)
            if value not in (None, "", []):
                detail[key] = value

        if detail:
            details.append(detail)

    return details


def _normalize_single_result(
    *,
    stedi_resp: Dict[str, Any],
    payer_id: str,
    include_raw: bool,
) -> EligibilityResultSummary:
    coverage_status = parse_coverage_status(stedi_resp)
    effective_date, end_date = parse_plan_dates(stedi_resp)
    error_messages = extract_error_messages(stedi_resp)
    copay, deductible = _extract_copay_and_deductible(stedi_resp)
    plan_info = _extract_plan_info(stedi_resp)
    copay_details = _extract_copay_details(stedi_resp)
    plan_info_details = _extract_plan_info_details(stedi_resp)

    trimmed_raw = None
    if include_raw:
        trimmed_raw = {
            "benefitsInformation": stedi_resp.get("benefitsInformation"),
            "planDateInformation": stedi_resp.get("planDateInformation"),
            "statusInformation": stedi_resp.get("statusInformation"),
        }
        if error_messages:
            trimmed_raw["errors"] = error_messages

    return EligibilityResultSummary(
        coverageStatus=coverage_status,
        effectiveDate=effective_date,
        endDate=end_date,
        copay=copay,
        copayDetails=copay_details,
        deductible=deductible,
        planInfo=plan_info,
        planInfoDetails=plan_info_details,
        insuranceStatus=coverage_status,
        checkedAt=datetime.now(timezone.utc),
        payerIdUsed=payer_id,
        errorMessages=error_messages,
        raw=trimmed_raw,
    )


def _to_item_status(entry: Dict[str, Any]) -> BatchEligibilityItemStatus:
    return BatchEligibilityItemStatus(
        rowId=entry["rowId"],
        status=entry["status"],
        lastVerificationId=entry.get("lastVerificationId"),
        error=entry.get("error"),
        result=entry.get("result"),
    )


def _to_batch_response(batch_id: str) -> BatchEligibilityStatusResponse:
    batch = _batch_store[batch_id]
    items = [_to_item_status(i) for i in batch["items"]]
    pending = sum(1 for i in batch["items"] if i["status"] == "pending")
    completed = sum(1 for i in batch["items"] if i["status"] == "completed")
    failed = sum(1 for i in batch["items"] if i["status"] == "failed")
    return BatchEligibilityStatusResponse(
        batchId=batch_id,
        stediBatchId=batch.get("stediBatchId"),
        total=len(batch["items"]),
        pending=pending,
        completed=completed,
        failed=failed,
        items=items,
    )


@router.post("/eligibility-check", response_model=EligibilityCheckResponse)
async def eligibility_check(body: EligibilityCheckRequest) -> EligibilityCheckResponse:
    logger.info(
        "eligibility_check:start payerName=%s providerOrg=%s patientId=%s memberId=%s includeRaw=%s",
        body.payerName,
        body.providerOrganizationName,
        body.patientId,
        "***" if body.memberId else "(none)",
        body.includeRaw,
    )
    if not settings.STEDI_API_KEY:
        logger.error("eligibility_check:missing_stedi_api_key")
        raise HTTPException(
            status_code=500,
            detail="STEDI_API_KEY is not configured on the server.",
        )

    dob_yyyymmdd = normalize_to_yyyymmdd(body.subscriberDateOfBirth)
    if not dob_yyyymmdd:
        logger.warning("eligibility_check:invalid_dob_format value=%s", body.subscriberDateOfBirth)
        raise HTTPException(
            status_code=400,
            detail="Invalid DOB format. Use MM/DD/YYYY or YYYY-MM-DD.",
        )

    try:
        payer_id = await search_payer_id(body.payerName)
    except StediAPIError as exc:
        logger.error(
            "eligibility_check:payer_search_failed payer=%s status=%s body=%s",
            body.payerName,
            exc.status,
            exc.body,
        )
        raise HTTPException(
            status_code=502,
            detail={
                "error": "STEDI_ERROR",
                "message": "Payer search failed",
                "details": {"status": exc.status, "body": exc.body},
            },
        )

    try:
        stedi_resp = await check_eligibility(
            payer_id=payer_id,
            provider_org=body.providerOrganizationName,
            provider_npi=body.providerNpi,
            subscriber_first=body.subscriberFirstName,
            subscriber_last=body.subscriberLastName,
            subscriber_dob=dob_yyyymmdd,
            member_id=body.memberId,
            patient_id=body.patientId,
        )
    except ValueError as exc:
        logger.warning("eligibility_check:invalid_input error=%s", exc)
        raise HTTPException(status_code=400, detail=str(exc))
    except StediAPIError as exc:
        logger.error(
          "eligibility_check:stedi_error status=%s payer_id=%s patient_id=%s body=%s",
          exc.status,
          payer_id,
          body.patientId,
          exc.body,
        )
        raise HTTPException(
            status_code=502,
            detail={
                "error": "STEDI_ERROR",
                "message": "Eligibility check failed",
                "details": {"status": exc.status, "body": exc.body},
            },
        )
    except Exception:
        logger.exception("Unexpected eligibility error")
        raise HTTPException(status_code=500, detail="Unexpected server error")

    normalized = _normalize_single_result(
        stedi_resp=stedi_resp,
        payer_id=payer_id,
        include_raw=body.includeRaw,
    )

    logger.info(
        "eligibility_check:success payerName=%s payerIdUsed=%s coverage=%s eff=%s end=%s errors=%s",
        body.payerName,
        payer_id,
        normalized.coverageStatus,
        normalized.effectiveDate,
        normalized.endDate,
        normalized.errorMessages,
    )

    return EligibilityCheckResponse(
        coverageStatus=normalized.coverageStatus,
        effectiveDate=normalized.effectiveDate,
        endDate=normalized.endDate,
        copay=normalized.copay,
        copayDetails=normalized.copayDetails,
        deductible=normalized.deductible,
        planInfo=normalized.planInfo,
        planInfoDetails=normalized.planInfoDetails,
        insuranceStatus=normalized.insuranceStatus,
        errorMessages=normalized.errorMessages,
        payerIdUsed=normalized.payerIdUsed or payer_id,
        checkedAt=normalized.checkedAt,
        raw=normalized.raw,
    )


@router.post("/payer-names", response_model=PayerNameResolveResponse)
async def resolve_payer_names(body: PayerNameResolveRequest) -> PayerNameResolveResponse:
    unique_ids: List[str] = []
    seen: set[str] = set()
    for raw in body.payerIds:
        key = str(raw).strip()
        if not key:
            continue
        lower = key.lower()
        if lower in seen:
            continue
        seen.add(lower)
        unique_ids.append(key)

    resolved_items: List[PayerNameResolvedItem] = []
    unresolved: List[str] = []

    for payer_id in unique_ids:
        try:
            payer_name = await resolve_payer_name_from_id(payer_id)
        except Exception as exc:
            logger.warning(
                "resolve_payer_names: lookup failed payer_id=%s error=%s",
                payer_id,
                exc,
            )
            payer_name = None

        if payer_name:
            resolved_items.append(
                PayerNameResolvedItem(
                    payerId=payer_id,
                    payerName=payer_name,
                )
            )
        else:
            unresolved.append(payer_id)

    return PayerNameResolveResponse(
        items=resolved_items,
        unresolvedPayerIds=unresolved,
    )


async def _refresh_batch_from_stedi(batch_id: str) -> None:
    batch = _batch_store.get(batch_id)
    if not batch or not batch.get("stediBatchId"):
        return

    stedi_batch_id = batch["stediBatchId"]
    by_submitter_id = {
        str(r.get("lastVerificationId")): r
        for r in batch["items"]
        if r.get("lastVerificationId")
    }

    # 1) Pull per-item processing states from the batch items endpoint.
    # This endpoint returns all items (pending/started/completed/failed) and helps
    # us mark hard failures even before polling full 271 payloads.
    page_token: Optional[str] = None
    while True:
        items_resp = await get_batch_eligibility_items(
            batch_id=stedi_batch_id,
            page_size=1000,
            page_token=page_token,
        )
        batch_items = items_resp.get("items") or []
        for item in batch_items:
            if not isinstance(item, dict):
                continue
            additional = item.get("additionalInfo") or {}
            eligibility = additional.get("eligibility") or {}
            submitter_id = eligibility.get("submitterTransactionIdentifier")
            if not submitter_id:
                continue
            row_entry = by_submitter_id.get(str(submitter_id))
            if not row_entry:
                continue

            state = str(item.get("state") or "").upper()
            search_status = str(eligibility.get("eligibilitySearchStatus") or "").lower()

            if state in {"VALIDATION_FAILED", "COMPLETED_WITH_ERRORS"} or search_status == "failed":
                row_entry["status"] = "failed"
                aaa_errors = eligibility.get("aaaErrors")
                if isinstance(aaa_errors, list) and aaa_errors:
                    messages: List[str] = []
                    for err in aaa_errors:
                        if isinstance(err, dict):
                            code = err.get("code")
                            description = err.get("description")
                            if code and description:
                                messages.append(f"AAA {code}: {description}")
                            elif code:
                                messages.append(f"AAA {code}")
                            elif description:
                                messages.append(str(description))
                    row_entry["error"] = "; ".join(messages) or row_entry.get("error") or "Eligibility check failed"
                else:
                    row_entry["error"] = row_entry.get("error") or "Eligibility check failed"

        page_token = items_resp.get("nextPageToken")
        if not page_token:
            break

    # 2) Poll completed 271 payloads and populate detailed result fields.
    page_token: Optional[str] = None
    seen = 0

    while True:
        poll_resp = await poll_batch_eligibility(
            batch_id=stedi_batch_id,
            page_size=20,
            page_token=page_token,
        )
        items = poll_resp.get("items") or []
        for item in items:
            if not isinstance(item, dict):
                continue
            submitter_id = item.get("submitterTransactionIdentifier")
            if not submitter_id:
                continue
            row_entry = by_submitter_id.get(str(submitter_id))
            if not row_entry:
                continue

            status_val = str(item.get("status") or "").upper()
            if status_val in {"ERROR", "FAILED"}:
                row_entry["status"] = "failed"
                row_entry["error"] = "; ".join(extract_error_messages(item)) or "Eligibility check failed"
            else:
                row_entry["status"] = "completed"
                row_entry["error"] = ""
                row_entry["result"] = _normalize_single_result(
                    stedi_resp=item,
                    payer_id=str(item.get("payerId") or item.get("tradingPartnerServiceId") or ""),
                    include_raw=batch.get("includeRaw", False),
                )
            seen += 1

        page_token = poll_resp.get("nextPageToken")
        if not page_token:
            break

    batch["updatedAt"] = datetime.now(timezone.utc).isoformat()
    if seen == 0:
        # no new rows yet; keep pending statuses until next poll
        return


@router.post("/eligibility-batch", response_model=BatchEligibilitySubmitResponse)
async def eligibility_batch_submit(
    body: BatchEligibilitySubmitRequest,
) -> BatchEligibilitySubmitResponse:
    if not settings.STEDI_API_KEY:
        raise HTTPException(
            status_code=500,
            detail="STEDI_API_KEY is not configured on the server.",
        )

    batch_id = str(uuid4())
    stedi_items: List[Dict[str, Any]] = []
    store_items: List[Dict[str, Any]] = []

    for entry in body.items:
        dob_yyyymmdd = normalize_to_yyyymmdd(entry.subscriberDateOfBirth)
        submitter_id = f"{entry.rowId}-{uuid4().hex[:10]}"
        if not dob_yyyymmdd:
            store_items.append(
                {
                    "rowId": entry.rowId,
                    "status": "failed",
                    "lastVerificationId": submitter_id,
                    "error": "Invalid DOB format. Use MM/DD/YYYY or YYYY-MM-DD.",
                    "result": None,
                }
            )
            continue

        try:
            payer_id = await search_payer_id(entry.payerName)
        except Exception as exc:
            store_items.append(
                {
                    "rowId": entry.rowId,
                    "status": "failed",
                    "lastVerificationId": submitter_id,
                    "error": f"Payer search failed: {exc}",
                    "result": None,
                }
            )
            continue

        stedi_items.append(
            {
                "tradingPartnerServiceId": payer_id,
                "provider": {
                    "organizationName": entry.providerOrganizationName,
                    "npi": entry.providerNpi,
                },
                "subscriber": {
                    "firstName": entry.subscriberFirstName,
                    "lastName": entry.subscriberLastName,
                    "dateOfBirth": dob_yyyymmdd,
                    **({"memberId": entry.memberId} if entry.memberId else {}),
                },
                "encounter": {"serviceTypeCodes": ["30"]},
                "externalPatientId": entry.patientId,
                "submitterTransactionIdentifier": submitter_id,
            }
        )
        store_items.append(
            {
                "rowId": entry.rowId,
                "status": "pending",
                "lastVerificationId": submitter_id,
                "error": None,
                "result": None,
            }
        )

    _batch_store[batch_id] = {
        "batchId": batch_id,
        "stediBatchId": None,
        "items": deepcopy(store_items),
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "includeRaw": body.includeRaw,
    }

    if stedi_items:
        try:
            batch_name = _sanitize_stedi_batch_name(
                body.batchName,
                batch_id,
            )
            submit_resp = await submit_batch_eligibility(
                items=stedi_items,
                batch_name=batch_name,
            )
            _batch_store[batch_id]["stediBatchId"] = submit_resp.get("batchId")
        except StediAPIError as exc:
            for row in _batch_store[batch_id]["items"]:
                if row["status"] == "pending":
                    row["status"] = "failed"
                    row["error"] = (
                        f"Batch submit failed (status {exc.status}): {exc.body}"
                    )
        except Exception as exc:
            for row in _batch_store[batch_id]["items"]:
                if row["status"] == "pending":
                    row["status"] = "failed"
                    row["error"] = f"Batch submit failed: {exc}"

    snapshot = _to_batch_response(batch_id)
    return BatchEligibilitySubmitResponse(
        **snapshot.model_dump(),
    )


@router.get("/eligibility-batch/{batch_id}", response_model=BatchEligibilityStatusResponse)
async def eligibility_batch_status(batch_id: str) -> BatchEligibilityStatusResponse:
    batch = _batch_store.get(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")

    if batch.get("stediBatchId"):
        try:
            await _refresh_batch_from_stedi(batch_id)
        except Exception as exc:
            logger.warning("eligibility_batch_status: refresh failed batch_id=%s error=%s", batch_id, exc)

    return _to_batch_response(batch_id)


