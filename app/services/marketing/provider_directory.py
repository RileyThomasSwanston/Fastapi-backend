"""
Provider Directory Parsing + Enrichment
======================================

Capabilities
-----------
1) Parse provider-directory PDFs into a clean dataframe (name, specialty, phone, fax, address, city, state, zip).
2) Heuristics: tries table extraction first; falls back to text parsing.
3) Normalizes/validates phones; deduplicates rows.
4) Optional enrichment of missing fax numbers via NPPES Registry API.

Notes
-----
- Real-world directories vary wildly. This module provides solid defaults + easy hooks
  for payer-specific adapters (add a `parse_<payer>()` and call it from `parse_provider_directory`).
- External lookups:
    * NPPES Registry API (no key required): https://npiregistry.cms.hhs.gov/api/
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import pdfplumber
import pandas as pd
import re
import requests

try:
    import phonenumbers
except Exception:  # pragma: no cover
    phonenumbers = None  # graceful degrade if not installed

# ----------------------------
# Small utilities
# ----------------------------

PHONE_RE = re.compile(r"(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}")
FAX_TOKEN_RE = re.compile(r"\bfax\b", re.I)


def _safe_text(x: Any) -> str:
    return (x or "").strip()


def _normalize_phone(raw: str) -> str:
    s = _safe_text(raw)
    if not s:
        return s
    # Prefer phonenumbers if present
    if phonenumbers:
        try:
            num = phonenumbers.parse(s, "US")
            if phonenumbers.is_possible_number(num):
                return phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.NATIONAL)
        except Exception:
            pass
    # Fallback: normalize crude digits
    digits = re.sub(r"\D", "", s)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    return s


def _extract_phones_and_fax(text: str) -> Tuple[Optional[str], Optional[str]]:
    """Find the first phone and (if labeled) fax number in a text blob."""
    phone = None
    fax = None
    # try to find lines like "... Fax: 904-555-1212"
    for line in text.splitlines():
        nums = PHONE_RE.findall(line)
        if not nums:
            continue
        if FAX_TOKEN_RE.search(line):
            fax = _normalize_phone(nums[-1])
        elif not phone:
            phone = _normalize_phone(nums[0])
    # fallback: if only one number, treat as phone
    if not phone and fax:
        phone, fax = fax, None
    return phone, fax


def _dedupe(df: pd.DataFrame, keys: List[str]) -> pd.DataFrame:
    safe_keys = [k for k in keys if k in df.columns]
    if not safe_keys:
        return df
    return df.drop_duplicates(subset=safe_keys, keep="first").reset_index(drop=True)


# ----------------------------
# PDF Parsing
# ----------------------------

@dataclass
class ParseOptions:
    table_settings: Optional[Dict[str, Any]] = None
    min_confidence: float = 0.5  # reserved for future ML improvements


DEFAULT_TABLE_SETTINGS = {
    "vertical_strategy": "lines",
    "horizontal_strategy": "lines",
    "intersection_tolerance": 5,
}


def _parse_tables(page: pdfplumber.page.Page, table_settings: Dict[str, Any]) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for tbl in page.extract_tables(table_settings=table_settings) or []:
        if not tbl or len(tbl) < 2:
            continue
        headers = [(_safe_text(h) or f"col{i}").lower() for i, h in enumerate(tbl[0])]
        for row in tbl[1:]:
            if not any(_safe_text(c) for c in row):
                continue
            rec = {headers[i]: _safe_text(v) for i, v in enumerate(row)}
            # map common header variants
            name = rec.get("name") or rec.get("provider") or rec.get("provider name") or ""
            spec = rec.get("specialty") or rec.get("specialities") or rec.get("specialities/clinic") or ""
            phone = rec.get("phone") or rec.get("telephone") or ""
            fax = rec.get("fax") or ""
            addr = rec.get("address") or rec.get("address 1") or ""
            city = rec.get("city") or ""
            state = rec.get("state") or ""
            zipp = rec.get("zip") or rec.get("zipcode") or rec.get("zip code") or ""
            if not (name or spec or phone or fax or addr):
                # this table may not be a provider table
                continue
            out.append(
                {
                    "name": _safe_text(name),
                    "specialty": _safe_text(spec),
                    "phone": _normalize_phone(phone),
                    "fax": _normalize_phone(fax),
                    "address": _safe_text(addr),
                    "city": _safe_text(city),
                    "state": _safe_text(state),
                    "zip": _safe_text(zipp),
                }
            )
    return out


def _parse_text(page: pdfplumber.page.Page) -> List[Dict[str, str]]:
    """
    Basic text-mode heuristic:
    - Split by lines
    - Group in blocks separated by blank lines or obvious separators
    - Extract name/specialty from the top lines, phone/fax via regex
    """
    out: List[Dict[str, str]] = []
    text = page.extract_text() or ""
    if not text.strip():
        return out

    blocks: List[List[str]] = [[]]
    for line in text.splitlines():
        if _safe_text(line):
            blocks[-1].append(line)
        else:
            if blocks[-1]:
                blocks.append([])
    if not blocks[-1]:
        blocks.pop()

    for blk in blocks:
        joined = "\n".join(blk)
        phone, fax = _extract_phones_and_fax(joined)

        name = _safe_text(blk[0]) if blk else ""
        specialty = ""
        # try to detect specialty on second line or lines containing slashes/commas
        if len(blk) > 1:
            cand = _safe_text(blk[1])
            if 2 <= len(cand) <= 80:
                specialty = cand

        addr = ""
        city = state = zipp = ""
        for ln in blk:
            if re.search(r"\b[A-Z]{2}\b\s+\d{5}(-\d{4})?", ln):
                addr = ln
                m = re.search(r"(.+),\s*([A-Z]{2})\s+(\d{5}(?:-\d{4})?)", ln)
                if m:
                    city = _safe_text(m.group(1))
                    state = _safe_text(m.group(2))
                    zipp = _safe_text(m.group(3))
                break

        if name or phone or fax:
            out.append(
                {
                    "name": name,
                    "specialty": specialty,
                    "phone": _normalize_phone(phone or ""),
                    "fax": _normalize_phone(fax or ""),
                    "address": addr,
                    "city": city,
                    "state": state,
                    "zip": zipp,
                }
            )
    return out


def parse_provider_directory(pdf_path: str, options: Optional[ParseOptions] = None) -> pd.DataFrame:
    """
    Parse a provider-directory PDF into a dataframe with canonical columns.

    Columns: name, specialty, phone, fax, address, city, state, zip
    """
    pdf_file = Path(pdf_path)
    if not pdf_file.exists():
        raise FileNotFoundError(f"Provider directory not found: {pdf_path}")

    options = options or ParseOptions(table_settings=DEFAULT_TABLE_SETTINGS)

    rows: List[Dict[str, str]] = []
    with pdfplumber.open(pdf_file) as pdf:
        for page in pdf.pages:
            # Try table parsing first
            rows.extend(_parse_tables(page, options.table_settings or DEFAULT_TABLE_SETTINGS))
            # Fallback to text parsing if page yielded no rows
            if not rows or (rows and len(rows) < 2):
                rows.extend(_parse_text(page))

    if not rows:
        return pd.DataFrame(columns=["name", "specialty", "phone", "fax", "address", "city", "state", "zip"])

    df = pd.DataFrame(rows)
    # Normalize columns
    for c in ["name", "specialty", "phone", "fax", "address", "city", "state", "zip"]:
        if c not in df.columns:
            df[c] = ""
        df[c] = df[c].fillna("").astype(str).str.strip()

    # Remove obvious junk
    df = df[df["name"].str.len() > 1].copy()

    # Deduplicate by (name, phone) or (name, address)
    df = _dedupe(df, ["name", "phone"])
    df = _dedupe(df, ["name", "address"])

    # Final phone normalization pass
    df["phone"] = df["phone"].map(_normalize_phone)
    df["fax"] = df["fax"].map(_normalize_phone)

    return df.reset_index(drop=True)


# ----------------------------
# NPPES (fax enrichment)
# ----------------------------

def nppes_search(
    *,
    first_name: Optional[str] = None,
    last_name: Optional[str] = None,
    organization_name: Optional[str] = None,
    city: Optional[str] = None,
    state: Optional[str] = None,
    limit: int = 3,
) -> List[Dict[str, Any]]:
    """
    Query the public NPPES registry API for a person or organization.
    Returns a list of raw results (trimmed).
    """
    base = "https://npiregistry.cms.hhs.gov/api/"
    params: Dict[str, Any] = {"version": "2.1", "limit": limit}
    if organization_name:
        params["organization_name"] = organization_name
    else:
        if first_name:
            params["first_name"] = first_name
        if last_name:
            params["last_name"] = last_name
    if city:
        params["city"] = city
    if state:
        params["state"] = state

    r = requests.get(base, params=params, timeout=15)
    r.raise_for_status()
    data = r.json() or {}
    return data.get("results") or []


def _split_name(full_name: str) -> Tuple[Optional[str], Optional[str]]:
    name = _safe_text(full_name)
    if not name:
        return None, None
    # Very rough split; adjust for "Lastname, Firstname"
    if "," in name:
        last, first = [x.strip() for x in name.split(",", 1)]
        return first or None, last or None
    parts = name.split()
    if len(parts) == 1:
        return None, parts[0]
    return parts[0], parts[-1]


def enrich_fax_from_nppes(row: Dict[str, str]) -> Dict[str, str]:
    """
    If row['fax'] is missing, try to fetch fax via NPPES Registry.
    Attempts org-name first; then person-first/last.
    """
    out = row.copy()
    if _safe_text(out.get("fax")):
        return out  # nothing to do

    first, last = _split_name(out.get("name", ""))
    results: List[Dict[str, Any]] = []
    # Try organization lookup if the name looks like a group/clinic
    if out["name"].upper().endswith(("LLC", "INC", "GROUP", "CLINIC", "CENTER")):
        results = nppes_search(organization_name=out["name"], city=out.get("city"), state=out.get("state"))
    # Else try individual
    if not results:
        results = nppes_search(first_name=first, last_name=last, city=out.get("city"), state=out.get("state"))

    for res in results:
        # practiceLocations may contain fax
        for pl in res.get("practiceLocations") or []:
            fax = _normalize_phone(pl.get("fax_number") or "")
            phone = _normalize_phone(pl.get("telephone_number") or "")
            if fax:
                out["fax"] = fax
                if not out.get("phone"):
                    out["phone"] = phone
                return out

        # some results place fax in 'addresses'
        for addr in res.get("addresses") or []:
            fax = _normalize_phone(addr.get("fax_number") or "")
            phone = _normalize_phone(addr.get("telephone_number") or "")
            if fax:
                out["fax"] = fax
                if not out.get("phone"):
                    out["phone"] = phone
                return out

    return out


def enrich_missing_faxes(df: pd.DataFrame, limit: Optional[int] = None) -> pd.DataFrame:
    """
    Attempt to populate missing 'fax' values using NPPES.
    `limit` limits how many rows we try to enrich (helpful for rate control in tests).
    """
    rows = df.to_dict(orient="records")
    count = 0
    for i, row in enumerate(rows):
        if limit is not None and count >= limit:
            break
        if not _safe_text(row.get("fax")):
            rows[i] = enrich_fax_from_nppes(row)
            count += 1
    return pd.DataFrame(rows)


# ----------------------------
# IO helpers
# ----------------------------

def export_to_csv(df: pd.DataFrame, out_path: str) -> str:
    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_file, index=False)
    return str(out_file)


def export_to_json(df: pd.DataFrame, out_path: str) -> str:
    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    df.to_json(out_file, orient="records", indent=2)
    return str(out_file)


def search_provider(
    df: pd.DataFrame,
    *,
    name: Optional[str] = None,
    specialty: Optional[str] = None,
    city: Optional[str] = None,
    state: Optional[str] = None,
) -> pd.DataFrame:
    res = df
    if name:
        res = res[res["name"].str.contains(name, case=False, na=False)]
    if specialty:
        res = res[res["specialty"].str.contains(specialty, case=False, na=False)]
    if city:
        res = res[res["city"].str.contains(city, case=False, na=False)]
    if state:
        res = res[res["state"].str.contains(state, case=False, na=False)]
    return res.reset_index(drop=True)
