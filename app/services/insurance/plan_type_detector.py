"""
Insurance Plan Type Detection Service

Detects insurance plan type from insurance name and plan keywords based on Tracie's requirements.
"""
from typing import Optional, Dict, List
import re

# Plan type keywords mapping
PLAN_TYPE_KEYWORDS: Dict[str, List[str]] = {
    "Medicare Advantage": [
        "medicare advantage", "ma", "mapd", "ppo mapd", "medicare adv",
        "gold", "choice", "humana medicare", "humana & medicare"
    ],
    "Medicaid": [
        "medicaid", "mcd", "medicaid plan", "humana medicaid", "humana mcd"
    ],
    "Commercial": [
        "commercial", "group", "employer", "humana commercial"
    ],
    "D-SNP": [
        "d-snp", "dsnp", "dual", "dual eligible", "dual snp", "medicare medicaid"
    ],
    "Straight Medicare": [
        "medicare", "original medicare", "traditional medicare", "straight medicare",
        "traditional", "straight"
    ],
}

# Insurance-specific contract rules from Tracie
INSURANCE_CONTRACT_RULES: Dict[str, Dict[str, bool]] = {
    "careplus": {
        "all": True,  # All products accepted
    },
    "devoted": {
        "all": True,  # All products accepted
    },
    "humana": {
        "medicare_advantage": True,
        "gold": True,
        "choice": True,
        "ppo_mapd": True,
        "medicaid": False,
        "commercial": False,
        "d-snp": True,  # Medicare primary, Medicaid secondary
    },
    "united health": {
        "all": False,  # Never get contract
    },
    "unitedhealthcare": {
        "all": False,  # Never get contract
    },
}


def normalize_text(text: Optional[str]) -> str:
    """Normalize text for matching."""
    if not text:
        return ""
    return re.sub(r"[^\w\s]", "", text.lower().strip())


def detect_plan_type(
    insurance_name: Optional[str],
    plan_keywords: Optional[str] = None,
    member_id: Optional[str] = None,
) -> Optional[str]:
    """
    Detect insurance plan type from insurance name and plan keywords.
    
    Args:
        insurance_name: Name of insurance company (e.g., "Humana", "United Health")
        plan_keywords: Plan type keywords from PDF extraction (e.g., "Medicare Advantage", "MCD")
        member_id: Member ID (sometimes contains plan type indicators)
    
    Returns:
        Detected plan type or None if cannot be determined
    """
    if not insurance_name:
        return None
    
    # Combine all searchable text
    search_text = normalize_text(insurance_name)
    if plan_keywords:
        search_text += " " + normalize_text(plan_keywords)
    if member_id:
        search_text += " " + normalize_text(member_id)
    
    # Check for D-SNP first (most specific)
    for keyword in PLAN_TYPE_KEYWORDS["D-SNP"]:
        if keyword in search_text:
            return "D-SNP"
    
    # Check for Medicare Advantage
    for keyword in PLAN_TYPE_KEYWORDS["Medicare Advantage"]:
        if keyword in search_text:
            return "Medicare Advantage"
    
    # Check for Medicaid
    for keyword in PLAN_TYPE_KEYWORDS["Medicaid"]:
        if keyword in search_text:
            return "Medicaid"
    
    # Check for Commercial
    for keyword in PLAN_TYPE_KEYWORDS["Commercial"]:
        if keyword in search_text:
            return "Commercial"
    
    # Check for Straight Medicare (check last to avoid false positives)
    for keyword in PLAN_TYPE_KEYWORDS["Straight Medicare"]:
        if keyword in search_text and "advantage" not in search_text:
            return "Straight Medicare"
    
    # If insurance name contains "medicare" but no other indicators, assume Straight Medicare
    if "medicare" in search_text and "advantage" not in search_text and "ma" not in search_text:
        return "Straight Medicare"
    
    return None


def get_plan_type_from_availity_response(availity_response: Dict) -> Optional[str]:
    """
    Extract plan type from Availity API response.
    
    Args:
        availity_response: Parsed Availity eligibility response
    
    Returns:
        Detected plan type or None
    """
    # Extract text from Availity response
    payer_name = normalize_text(availity_response.get("payer", {}).get("name", ""))
    plan_name = normalize_text(availity_response.get("plan", {}).get("name", ""))
    plan_desc = normalize_text(availity_response.get("plan", {}).get("description", ""))
    
    search_text = f"{payer_name} {plan_name} {plan_desc}"
    
    # Use same detection logic
    return detect_plan_type(None, search_text)



