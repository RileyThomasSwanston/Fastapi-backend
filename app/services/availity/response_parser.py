"""
Availity Response Parser

Parses Availity API responses to extract plan type and other insurance details.
"""
from typing import Optional, Dict, Any
from ..insurance.plan_type_detector import get_plan_type_from_availity_response


def parse_plan_type_from_availity(availity_response: Dict[str, Any]) -> Optional[str]:
    """
    Parse plan type from Availity eligibility response.
    
    Args:
        availity_response: Parsed Availity response from check_eligibility()
    
    Returns:
        Detected plan type or None
    """
    return get_plan_type_from_availity_response(availity_response)


def is_eligibility_active(availity_response: Dict[str, Any]) -> bool:
    """
    Check if eligibility response indicates active coverage.
    
    Args:
        availity_response: Parsed Availity response
    
    Returns:
        True if member is active, False otherwise
    """
    plan_status = availity_response.get("planStatus", "").lower()
    
    # Check if plan status indicates active
    if plan_status.startswith("active"):
        return True
    
    # Check termination date
    termination_date = availity_response.get("terminationDate")
    if termination_date:
        from datetime import datetime, date
        # If termination date is in the future or today, still active
        try:
            if isinstance(termination_date, str):
                term_date = datetime.fromisoformat(termination_date.replace("Z", "+00:00")).date()
            elif isinstance(termination_date, date):
                term_date = termination_date
            else:
                return False
            
            today = date.today()
            if term_date >= today:
                return True
        except (ValueError, AttributeError):
            pass
    
    # Default to False if cannot determine
    return False


def extract_insurance_details(availity_response: Dict[str, Any]) -> Dict[str, Any]:
    """
    Extract comprehensive insurance details from Availity response.
    
    Args:
        availity_response: Parsed Availity response
    
    Returns:
        Dictionary with extracted details:
        {
            "plan_type": Optional[str],
            "is_active": bool,
            "payer_name": Optional[str],
            "plan_name": Optional[str],
            "effective_date": Optional[str],
            "termination_date": Optional[str],
            "group_number": Optional[str],
        }
    """
    plan_obj = availity_response.get("plan", {})
    payer_obj = availity_response.get("payer", {})
    
    return {
        "plan_type": parse_plan_type_from_availity(availity_response),
        "is_active": is_eligibility_active(availity_response),
        "payer_name": payer_obj.get("name") if isinstance(payer_obj, dict) else None,
        "plan_name": plan_obj.get("name") if isinstance(plan_obj, dict) else None,
        "effective_date": availity_response.get("effectiveDate"),
        "termination_date": availity_response.get("terminationDate"),
        "group_number": availity_response.get("groupNumber"),
        "plan_status": availity_response.get("planStatus"),
    }

