"""
Medicare ID Detection Service

Detects if a member ID is actually an original Medicare ID (MBI - Medicare Beneficiary Identifier).
"""
import re
from typing import Optional


def is_medicare_beneficiary_identifier(member_id: Optional[str]) -> bool:
    """
    Check if a member ID is in Medicare Beneficiary Identifier (MBI) format.
    
    MBI Format:
    - 11 characters
    - Contains numbers (0-9) and uppercase letters (A-Z)
    - Excludes letters: S, L, O, I, B, Z (to avoid confusion with numbers)
    - Pattern: 1C23456DE89 (example)
    
    Args:
        member_id: Member ID to check
    
    Returns:
        True if the ID matches MBI format, False otherwise
    """
    if not member_id:
        return False
    
    # Remove spaces and hyphens (sometimes formatted with separators)
    cleaned = re.sub(r'[\s\-]', '', member_id.upper())
    
    # Must be exactly 11 characters
    if len(cleaned) != 11:
        return False
    
    # MBI format: 11 characters, alphanumeric, excluding S, L, O, I, B, Z
    # Pattern: Position 1 = number, positions 2-9 = number or letter (excluding SLOIBZ), 
    #          positions 10-11 = number or letter (excluding SLOIBZ)
    mbi_pattern = re.compile(r'^[0-9][0-9A-RT-Y]{9}$')
    
    return bool(mbi_pattern.match(cleaned))


def detect_and_assign_medicare_ids(
    member_id: Optional[str],
    original_medicare_id: Optional[str],
    payer_name: Optional[str],
    plan_type: Optional[str],
) -> tuple:
    """
    Intelligently detect and assign Medicare IDs.
    
    For Medicare plans (especially Straight Medicare), the "memberId" field
    might actually be the original Medicare ID (MBI), not a plan-specific ID.
    
    Logic:
    1. If originalMedicareId is provided, use it as-is
    2. If memberId looks like an MBI and plan is Medicare-related, treat memberId as originalMedicareId
    3. Otherwise, keep memberId as plan-specific ID
    
    Args:
        member_id: Extracted member ID from PDF
        original_medicare_id: Extracted original Medicare ID from PDF (if separately provided)
        payer_name: Insurance payer name
        plan_type: Detected plan type
    
    Returns:
        Tuple of (member_id, original_medicare_id) with proper assignment
    """
    # If original Medicare ID is already provided, use it
    if original_medicare_id:
        return member_id, original_medicare_id
    
    # Check if this is a Medicare-related plan
    is_medicare_plan = False
    if payer_name:
        payer_lower = payer_name.lower()
        is_medicare_plan = (
            "medicare" in payer_lower or
            payer_lower.startswith("medicare")
        )
    
    if plan_type:
        plan_lower = plan_type.lower()
        is_medicare_plan = is_medicare_plan or (
            "medicare" in plan_lower or
            plan_lower in ["straight medicare", "medicare advantage", "d-snp"]
        )
    
    # If memberId looks like an MBI and this is a Medicare plan, treat it as original Medicare ID
    if member_id and is_medicare_plan and is_medicare_beneficiary_identifier(member_id):
        # For Medicare plans, the memberId IS the original Medicare ID
        # There may not be a separate plan-specific member ID
        return None, member_id  # memberId becomes originalMedicareId, no plan-specific ID
    
    # Default: keep memberId as plan-specific ID
    return member_id, original_medicare_id

