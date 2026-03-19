"""
Insurance Contract Status Service

Determines if an insurance plan is contracted based on insurance name and plan type.
Based on Tracie's contract rules.
"""
from typing import Optional, Literal
from .plan_type_detector import INSURANCE_CONTRACT_RULES, normalize_text


def check_contract_status(
    insurance_name: Optional[str],
    plan_type: Optional[str] = None,
) -> Literal["contracted", "not_contracted", "unknown"]:
    """
    Check if an insurance plan is contracted based on insurance name and plan type.
    
    Contract Rules (from Tracie):
    - CarePlus: All products accepted (contracted)
    - Devoted: All products accepted (contracted)
    - Humana:
      - Contracted: Medicare Advantage, Gold, Choice, PPO MAPD
      - Not Contracted: Medicaid (MCD), Commercial
    - United Health: Never contracted (always not contracted)
    - D-SNP: Medicare primary, Medicaid secondary (contracted for Medicare part)
    
    Args:
        insurance_name: Name of insurance company
        plan_type: Detected plan type (e.g., "Medicare Advantage", "Medicaid")
    
    Returns:
        "contracted", "not_contracted", or "unknown"
    """
    if not insurance_name:
        return "unknown"
    
    normalized_name = normalize_text(insurance_name)
    
    # United Health: Never contracted
    if "united health" in normalized_name or "unitedhealthcare" in normalized_name:
        return "not_contracted"
    
    # CarePlus: All products accepted
    if "careplus" in normalized_name:
        return "contracted"
    
    # Devoted: All products accepted
    if "devoted" in normalized_name:
        return "contracted"
    
    # Humana: Check based on plan type
    if "humana" in normalized_name:
        if not plan_type:
            return "unknown"
        
        normalized_plan = normalize_text(plan_type).replace(" ", "_")
        
        # D-SNP: Contracted (Medicare primary)
        if normalized_plan in ["d-snp", "dsnp"]:
            return "contracted"
        
        # Check Humana-specific rules
        humana_rules = INSURANCE_CONTRACT_RULES.get("humana", {})
        
        # Medicare Advantage variations
        if normalized_plan in ["medicare_advantage", "ma", "mapd", "ppo_mapd"]:
            return "contracted" if humana_rules.get("medicare_advantage") else "not_contracted"
        
        # Gold and Choice
        if normalized_plan in ["gold", "choice"]:
            return "contracted" if humana_rules.get(normalized_plan) else "not_contracted"
        
        # Medicaid
        if normalized_plan in ["medicaid", "mcd"]:
            return "not_contracted" if not humana_rules.get("medicaid") else "contracted"
        
        # Commercial
        if normalized_plan == "commercial":
            return "not_contracted" if not humana_rules.get("commercial") else "contracted"
        
        return "unknown"
    
    # Default: unknown (would need to be checked manually)
    return "unknown"



