"""
Thin Stedi healthcare client for payer search + real-time eligibility.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.core.config import settings
from app.utils.dates import normalize_to_yyyymmdd


logger = logging.getLogger(__name__)

BASE_URL = "https://healthcare.us.stedi.com/2024-04-01"
MANAGER_BASE_URL = "https://manager.us.stedi.com/2024-04-01"
PAYER_CACHE_TTL_SEC = 24 * 60 * 60  # 24 hours


class StediAPIError(Exception):
    """Raised when Stedi returns a non-2xx response."""

    def __init__(self, status: int, body: Any):
        super().__init__(f"Stedi API error {status}")
        self.status = status
        self.body = body


_payer_cache: dict[str, Tuple[str, float]] = {}
_payer_name_cache: dict[str, Tuple[str, float]] = {}


def _auth_headers() -> Dict[str, str]:
    return {
        "Authorization": settings.STEDI_API_KEY or "",
        "Content-Type": "application/json",
    }


async def _request(method: str, path: str, **kwargs) -> httpx.Response:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        resp = await client.request(method, path, headers=_auth_headers(), **kwargs)
        logger.debug("stedi_request method=%s path=%s status=%s", method, path, resp.status_code)
        return resp


async def _request_manager(method: str, path: str, **kwargs) -> httpx.Response:
    async with httpx.AsyncClient(base_url=MANAGER_BASE_URL, timeout=45.0) as client:
        resp = await client.request(method, path, headers=_auth_headers(), **kwargs)
        logger.debug("stedi_manager_request method=%s path=%s status=%s", method, path, resp.status_code)
        return resp


def _extract_payer_id(item: Dict[str, Any]) -> Optional[str]:
    """
    Extract payer ID from Stedi payer search response.
    Based on Stedi API docs, the response can have:
    - primaryPayerId
    - stediId (Stedi's internal ID)
    - tradingPartnerServiceId (what we need for eligibility checks)
    """
    # First, try the direct fields we need
    preferred_keys = [
        "tradingPartnerServiceId",  # This is what we need for eligibility
        "primaryPayerId",
        "payerId",
        "stediPayerId",
        "stediId",  # Stedi's internal ID
        "id",
    ]
    
    for key in preferred_keys:
        val = item.get(key)
        if val:
            return str(val)
    
    # Check nested structures
    # Sometimes the ID might be in a nested object
    if "payer" in item and isinstance(item["payer"], dict):
        for key in preferred_keys:
            val = item["payer"].get(key)
            if val:
                return str(val)
    
    # Check aliases array
    aliases = item.get("aliases") or []
    if isinstance(aliases, list):
        for alias in aliases:
            if isinstance(alias, dict):
                for key in preferred_keys:
                    val = alias.get(key)
                    if val:
                        return str(val)
            elif isinstance(alias, str):
                # Sometimes aliases are just strings (payer IDs)
                if alias.strip():
                    return str(alias)

    return None


def _get_cached_payer_id(payer_name: str) -> Optional[str]:
    key = payer_name.lower().strip()
    cached = _payer_cache.get(key)
    if not cached:
        return None
    value, expires_at = cached
    if expires_at > time.time():
        return value
    _payer_cache.pop(key, None)
    return None


def _set_cached_payer_id(payer_name: str, payer_id: str) -> None:
    key = payer_name.lower().strip()
    _payer_cache[key] = (payer_id, time.time() + PAYER_CACHE_TTL_SEC)


async def search_payer_id(payer_name: str) -> str:
    """
    Search for a payer id usable in tradingPartnerServiceId.
    """
    cached = _get_cached_payer_id(payer_name)
    if cached:
        return cached

    resp = await _request(
        "GET",
        "/payers/search",
        params={"query": payer_name, "eligibilityCheck": "SUPPORTED"},
    )
    if resp.status_code >= 400:
        body = resp.text
        logger.error("Stedi payer search failed (%s): %s", resp.status_code, body)
        raise StediAPIError(resp.status_code, _safe_json(resp))

    data = _safe_json(resp)
    items: List[Dict[str, Any]] = data.get("items", []) if isinstance(data, dict) else []
    if not items:
        logger.warning("No payer search matches for payer '%s'", payer_name)
        raise StediAPIError(404, {"message": "Payer not found"})

    first_item = items[0]
    payer_id = _extract_payer_id(first_item)
    if not payer_id:
        logger.error("Unable to extract payer ID from payer search result keys=%s", list(first_item.keys()))
        raise StediAPIError(422, {"message": "Unable to extract payer id"})

    _set_cached_payer_id(payer_name, payer_id)
    return payer_id


def _extract_payer_name(item: Dict[str, Any]) -> Optional[str]:
    name_keys = [
        "name",
        "payerName",
        "displayName",
        "organizationName",
        "legalName",
    ]
    for key in name_keys:
        value = item.get(key)
        if value and str(value).strip():
            return str(value).strip()

    payer = item.get("payer")
    if isinstance(payer, dict):
        for key in name_keys:
            value = payer.get(key)
            if value and str(value).strip():
                return str(value).strip()
    return None


def _get_cached_payer_name(payer_id: str) -> Optional[str]:
    key = str(payer_id).strip().lower()
    cached = _payer_name_cache.get(key)
    if not cached:
        return None
    value, expires_at = cached
    if expires_at > time.time():
        return value
    _payer_name_cache.pop(key, None)
    return None


def _set_cached_payer_name(payer_id: str, payer_name: str) -> None:
    key = str(payer_id).strip().lower()
    _payer_name_cache[key] = (payer_name, time.time() + PAYER_CACHE_TTL_SEC)


async def resolve_payer_name_from_id(payer_id: str) -> Optional[str]:
    raw_id = str(payer_id or "").strip()
    if not raw_id:
        return None

    cached = _get_cached_payer_name(raw_id)
    if cached:
        return cached

    resp = await _request(
        "GET",
        "/payers/search",
        params={"query": raw_id, "eligibilityCheck": "SUPPORTED"},
    )
    if resp.status_code >= 400:
        raise StediAPIError(resp.status_code, _safe_json(resp))

    data = _safe_json(resp)
    items: List[Dict[str, Any]] = data.get("items", []) if isinstance(data, dict) else []
    if not items:
        return None

    preferred: Optional[Dict[str, Any]] = None
    target = raw_id.lower()
    for item in items:
        if not isinstance(item, dict):
            continue
        extracted_id = _extract_payer_id(item)
        if extracted_id and extracted_id.strip().lower() == target:
            preferred = item
            break

    picked = preferred or next((i for i in items if isinstance(i, dict)), None)
    if not picked:
        return None

    payer_name = _extract_payer_name(picked)
    if payer_name:
        _set_cached_payer_name(raw_id, payer_name)
    return payer_name


async def check_eligibility(
    *,
    payer_id: str,
    provider_org: str,
    provider_npi: str,
    subscriber_first: str,
    subscriber_last: str,
    subscriber_dob: str,
    member_id: Optional[str],
    patient_id: str,
) -> Dict[str, Any]:
    """
    Call Stedi real-time eligibility check (JSON).
    """
    dob_yyyymmdd = normalize_to_yyyymmdd(subscriber_dob)
    if not dob_yyyymmdd:
        raise ValueError("Invalid subscriber DOB format")

    payload: Dict[str, Any] = {
        "tradingPartnerServiceId": payer_id,
        "provider": {"organizationName": provider_org, "npi": provider_npi},
        "subscriber": {
            "firstName": subscriber_first,
            "lastName": subscriber_last,
            "dateOfBirth": dob_yyyymmdd,
        },
        "encounter": {"serviceTypeCodes": ["30"]},
        "externalPatientId": patient_id,
    }
    if member_id:
        payload["subscriber"]["memberId"] = member_id

    resp = await _request(
        "POST",
        "/change/medicalnetwork/eligibility/v3",
        json=payload,
    )

    if resp.status_code >= 400:
        body = resp.text
        logger.error(
            "Stedi eligibility failed (%s) payer=%s patient=%s: %s",
            resp.status_code,
            payer_id,
            patient_id,
            body,
        )
        raise StediAPIError(resp.status_code, _safe_json(resp))

    return _safe_json(resp)


def parse_coverage_status(response: Dict[str, Any]) -> str:
    """
    Determine ACTIVE / INACTIVE / UNKNOWN from benefitsInformation.
    Also checks for errors that would prevent coverage determination.
    """
    # First, check for errors in top-level 'errors' field (Stedi v3 format)
    errors = response.get("errors")
    if errors:
        if isinstance(errors, list) and len(errors) > 0:
            for error_item in errors:
                if isinstance(error_item, dict):
                    error_code = error_item.get("code") or error_item.get("errorCode")
                    if error_code:
                        error_code_str = str(error_code).strip()
                        # Common error codes that mean we can't determine coverage:
                        # 51 = Provider Not on File
                        # Other error codes might also indicate issues
                        if error_code_str in ["51", "52", "53"]:
                            return "UNKNOWN"
        elif isinstance(errors, dict):
            error_code = errors.get("code") or errors.get("errorCode")
            if error_code:
                error_code_str = str(error_code).strip()
                if error_code_str in ["51", "52", "53"]:
                    return "UNKNOWN"
    
    # Also check statusInformation (legacy format)
    status_info = response.get("statusInformation")
    if isinstance(status_info, list):
        for status_item in status_info:
            if isinstance(status_item, dict):
                # Check for error codes (like "51 Provider Not on File")
                error_code = status_item.get("code") or status_item.get("errorCode")
                if error_code:
                    error_code_str = str(error_code).strip()
                    # Common error codes that mean we can't determine coverage:
                    # 51 = Provider Not on File
                    # Other error codes might also indicate issues
                    if error_code_str in ["51", "52", "53"]:
                        return "UNKNOWN"  # Could be "ERROR" but UNKNOWN is safer
    
    # Check benefitsInformation for coverage status
    benefits = response.get("benefitsInformation")
    if not isinstance(benefits, list):
        return "UNKNOWN"

    active_codes = {"1", "2", "3", "4", "5"}
    inactive_codes = {"6", "7", "8"}

    for entry in benefits:
        if not isinstance(entry, dict):
            continue
        codes = {str(c) for c in entry.get("serviceTypeCodes") or []}
        if "30" not in codes:
            continue
        code = str(entry.get("code") or "").strip()
        if code in active_codes:
            return "ACTIVE"
    
    for entry in benefits:
        if not isinstance(entry, dict):
            continue
        codes = {str(c) for c in entry.get("serviceTypeCodes") or []}
        if "30" not in codes:
            continue
        code = str(entry.get("code") or "").strip()
        if code in inactive_codes:
            return "INACTIVE"

    return "UNKNOWN"


def extract_error_messages(response: Dict[str, Any]) -> list[str]:
    """
    Extract error messages from response.
    Checks both top-level 'errors' field and 'statusInformation'.
    Returns a list of error descriptions.
    """
    error_messages = []
    
    # Check top-level 'errors' field (Stedi v3 API format)
    errors = response.get("errors")
    if isinstance(errors, list):
        for error_item in errors:
            if isinstance(error_item, dict):
                code = error_item.get("code") or error_item.get("errorCode")
                description = error_item.get("description") or error_item.get("message") or error_item.get("text")
                if code:
                    error_msg = f"Error {code}"
                    if description:
                        error_msg += f": {description}"
                    error_messages.append(error_msg)
            elif isinstance(error_item, str):
                error_messages.append(error_item)
    elif isinstance(errors, dict):
        # Sometimes errors is a dict with code/description
        code = errors.get("code") or errors.get("errorCode")
        description = errors.get("description") or errors.get("message") or errors.get("text")
        if code:
            error_msg = f"Error {code}"
            if description:
                error_msg += f": {description}"
            error_messages.append(error_msg)
    
    # Also check statusInformation (legacy format)
    status_info = response.get("statusInformation")
    if isinstance(status_info, list):
        for status_item in status_info:
            if isinstance(status_item, dict):
                code = status_item.get("code") or status_item.get("errorCode")
                description = status_item.get("description") or status_item.get("message")
                if code:
                    error_msg = f"Error {code}"
                    if description:
                        error_msg += f": {description}"
                    error_messages.append(error_msg)
    
    return error_messages


def parse_plan_dates(response: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """
    Extract effective/end dates from planDateInformation and format as MM/DD/YYYY.
    """
    info = response.get("planDateInformation")
    if isinstance(info, list):
        info = info[0] if info else None
    if not isinstance(info, dict):
        return None, None

    effective_raw = info.get("eligibilityBegin") or info.get("planBegin")

    end_candidates = [
        info.get("planEnd"),
        info.get("eligibilityEnd"),
        info.get("policyExpiration"),
    ]
    end_raw = _earliest(end_candidates)

    from app.utils.dates import format_to_mmddyyyy

    return format_to_mmddyyyy(effective_raw), format_to_mmddyyyy(end_raw)


def _earliest(values: List[Any]) -> Optional[str]:
    dates = [str(v) for v in values if v]
    if not dates:
        return None
    return min(dates)


def _safe_json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except Exception:
        return {"message": resp.text}


async def submit_batch_eligibility(
    *,
    items: List[Dict[str, Any]],
    batch_name: Optional[str] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"items": items}
    if batch_name:
        payload["name"] = batch_name

    resp = await _request_manager(
        "POST",
        "/eligibility-manager/batch-eligibility",
        json=payload,
    )
    if resp.status_code >= 400:
        raise StediAPIError(resp.status_code, _safe_json(resp))
    return _safe_json(resp)


async def poll_batch_eligibility(
    *,
    batch_id: str,
    page_size: int = 200,
    page_token: Optional[str] = None,
) -> Dict[str, Any]:
    params: Dict[str, Any] = {
        "batchId": batch_id,
        "pageSize": max(1, min(page_size, 200)),
    }
    if page_token:
        params["pageToken"] = page_token

    resp = await _request_manager(
        "GET",
        "/eligibility-manager/polling/batch-eligibility",
        params=params,
    )
    if resp.status_code >= 400:
        raise StediAPIError(resp.status_code, _safe_json(resp))
    return _safe_json(resp)


async def get_batch_eligibility_items(
    *,
    batch_id: str,
    page_size: int = 1000,
    page_token: Optional[str] = None,
) -> Dict[str, Any]:
    params: Dict[str, Any] = {
        "pageSize": max(1, min(page_size, 1000)),
    }
    if page_token:
        params["pageToken"] = page_token

    resp = await _request_manager(
        "GET",
        f"/eligibility-manager/batch/{batch_id}/items",
        params=params,
    )
    if resp.status_code >= 400:
        raise StediAPIError(resp.status_code, _safe_json(resp))
    return _safe_json(resp)


