"""
Auto Insurance Check Service

Main orchestration service for processing insurance information from PDF extraction
and performing real-time Availity eligibility checks.
"""
from typing import List, Dict, Any, Optional
from datetime import datetime
import logging

from app.services.fax_PDF.schema import InsuranceInfo, PatientRegistrationPayload
from app.services.insurance.plan_type_detector import detect_plan_type
from app.services.insurance.contract_status import check_contract_status
from app.services.insurance.insurance_matcher import match_insurance_name
from app.services.availity.check_eligibility import check_eligibility
from app.services.availity.response_parser import (
    parse_plan_type_from_availity,
    is_eligibility_active,
    extract_insurance_details,
)
from app.services.availity.edi270_helpers import rel_code, gender_code
from app.services.peak.insurance import replace_patient_insurances
from app.services.insurance.medicare_id_detector import detect_and_assign_medicare_ids
from app.core.config import settings

logger = logging.getLogger(__name__)


def determine_hierarchy(insurance_info: InsuranceInfo, all_insurances: List[InsuranceInfo]) -> int:
    """
    Determine insurance hierarchy (1 = primary, 2 = secondary, etc.).
    
    If effective dates are available, earlier effective date = higher hierarchy (primary).
    Otherwise, use order in list.
    """
    if not all_insurances or len(all_insurances) == 1:
        return 1
    
    # Sort by effective date if available
    dated = [
        (idx, ins, datetime.fromisoformat(ins.effectiveDate) if ins.effectiveDate else datetime.max)
        for idx, ins in enumerate(all_insurances)
        if ins.effectiveDate
    ]
    
    if dated:
        dated.sort(key=lambda x: x[2])
        for rank, (idx, ins, _) in enumerate(dated, start=1):
            if ins == insurance_info:
                return rank
    
    # Fallback: use index in list
    try:
        return all_insurances.index(insurance_info) + 1
    except ValueError:
        return 1


def parse_date(date_str: Optional[str]) -> Optional[datetime]:
    """Parse date string to datetime object."""
    if not date_str:
        return None
    try:
        # Try ISO format first
        if "T" in date_str:
            return datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        # Try YYYY-MM-DD
        return datetime.strptime(date_str, "%Y-%m-%d")
    except (ValueError, AttributeError):
        return None


async def process_insurance_from_pdf(
    pdf_extraction_result: PatientRegistrationPayload,
    patient_id: int,
    patient_info: Dict[str, Any],  # first_name, last_name, dob, gender, state
) -> Dict[str, Any]:
    """
    Main orchestration function for insurance auto-check flow.
    
    Flow:
    1. Match insurance name to database
    2. Detect plan type
    3. Check contract status
    4. Perform Availity eligibility check
    5. Parse response and update plan type
    6. Store insurance timeline
    
    Args:
        pdf_extraction_result: Extracted patient data including insuranceInfo
        patient_id: Patient ID in database
        patient_info: Patient information needed for Availity check
    
    Returns:
        Dictionary with processing results for each insurance
    """
    results: List[Dict[str, Any]] = []
    insurance_timelines: List[Dict[str, Any]] = []
    
    if not pdf_extraction_result.insuranceInfo:
        logger.info(f"No insurance information found in PDF for patient {patient_id}")
        return {
            "processed": 0,
            "results": results,
            "timelines": insurance_timelines,
        }
    
    for insurance in pdf_extraction_result.insuranceInfo:
        if not insurance.payerName:
            logger.warning(f"Skipping insurance with no payer name")
            results.append({
                "insurance": insurance.dict(),
                "status": "skipped",
                "error": "No payer name provided",
            })
            continue
        
        try:
            # Step 1: Match insurance name to database
            matched_insurance = await match_insurance_name(insurance.payerName)
            if not matched_insurance:
                results.append({
                    "insurance": insurance.dict(),
                    "status": "unmatched",
                    "error": f"Insurance name '{insurance.payerName}' not found in database",
                })
                continue
            
            # Check if payer_id is available
            if not matched_insurance.get("availity_payer_id"):
                results.append({
                    "insurance": insurance.dict(),
                    "matched_insurance": matched_insurance,
                    "status": "no_payer_id",
                    "error": f"Insurance '{matched_insurance['name']}' has no Availity payer_id",
                })
                continue
            
            # Step 2: Detect plan type from extracted info
            plan_type = detect_plan_type(
                insurance_name=insurance.payerName,
                plan_keywords=insurance.planType,
                member_id=insurance.memberId,
            )
            
            # Step 2.5: Intelligently detect and assign Medicare IDs
            # For Medicare plans, memberId might actually be the original Medicare ID
            corrected_member_id, corrected_original_medicare_id = detect_and_assign_medicare_ids(
                member_id=insurance.memberId,
                original_medicare_id=insurance.originalMedicareId,
                payer_name=insurance.payerName,
                plan_type=plan_type,
            )
            
            # Step 3: Check contract status based on name and plan type
            contract_status = check_contract_status(
                insurance_name=insurance.payerName,
                plan_type=plan_type,
            )
            
            # Step 4: Perform Availity eligibility check
            # Use original Medicare ID if available, otherwise use plan-specific member ID
            # Prefer original Medicare ID as per Tracie's requirements
            member_id_to_use = corrected_original_medicare_id or corrected_member_id
            if not member_id_to_use:
                results.append({
                    "insurance": insurance.dict(),
                    "matched_insurance": matched_insurance,
                    "plan_type": plan_type,
                    "contract_status": contract_status,
                    "status": "no_member_id",
                    "error": "No member ID available for eligibility check",
                })
                continue
            
            # Prepare subscriber info (use subscriber info if different from patient)
            patient_first = insurance.subscriberFirstName or patient_info.get("first_name", "")
            patient_last = insurance.subscriberLastName or patient_info.get("last_name", "")
            patient_dob = insurance.subscriberDob or patient_info.get("dob", "")
            subscriber_relationship = insurance.subscriberRelationship or "self"
            
            # Convert relationship to 270 code
            relationship_code = rel_code(subscriber_relationship)
            
            # Convert gender to code
            gender_code_str = gender_code(patient_info.get("gender", ""))
            
            try:
                eligibility_result = await check_eligibility(
                    payer_id=matched_insurance["availity_payer_id"],
                    member_id=member_id_to_use,
                    subscriber_relationship=relationship_code,
                    patient_first=patient_first,
                    patient_last=patient_last,
                    patient_dob=patient_dob,
                    patient_gender=gender_code_str,
                    patient_state=patient_info.get("state"),
                    group_number=insurance.groupNumber,
                    provider_npi=settings.PROVIDER_NPI,
                    service_type="30",
                    as_of=None,  # Use current date for initial check
                )
                
                # Step 5: Parse Availity response and update plan type if available
                plan_type_from_response = parse_plan_type_from_availity(eligibility_result)
                if plan_type_from_response:
                    plan_type = plan_type_from_response
                    # Re-check contract status with confirmed plan type
                    contract_status = check_contract_status(
                        insurance_name=insurance.payerName,
                        plan_type=plan_type,
                    )
                
                # Extract additional details
                eligibility_details = extract_insurance_details(eligibility_result)
                is_active = eligibility_details["is_active"]
                
                # Use effective/termination dates from Availity if available, otherwise use PDF
                effective_date = eligibility_details.get("effective_date") or insurance.effectiveDate
                termination_date = eligibility_details.get("termination_date") or insurance.terminationDate
                
                # Step 6: Determine hierarchy
                hierarchy = determine_hierarchy(insurance, pdf_extraction_result.insuranceInfo)
                
                # Step 7: Create insurance timeline entry
                # Store original Medicare ID in subscriber_id if available (preferred)
                subscriber_id_to_store = corrected_original_medicare_id or member_id_to_use
                insurance_timeline = {
                    "insurance_id": matched_insurance["id"],
                    "hierarchy": hierarchy,
                    "subscriber_id": subscriber_id_to_store,  # Store original Medicare ID if available
                    "relationship_with": subscriber_relationship,
                    "effective_at": parse_date(effective_date),
                    "end_at": parse_date(termination_date) if termination_date else None,
                }
                insurance_timelines.append(insurance_timeline)
                
                results.append({
                    "insurance": insurance.dict(),
                    "matched_insurance": matched_insurance,
                    "plan_type": plan_type,
                    "contract_status": contract_status,
                    "corrected_member_id": corrected_member_id,  # Plan-specific ID (if any)
                    "corrected_original_medicare_id": corrected_original_medicare_id,  # Original Medicare ID (preferred)
                    "member_id_used_for_check": member_id_to_use,  # Which ID was used for Availity check
                    "eligibility": eligibility_result,
                    "eligibility_details": eligibility_details,
                    "is_active": is_active,
                    "timeline": insurance_timeline,
                    "status": "success",
                })
                
                logger.info(
                    f"Successfully processed insurance '{matched_insurance['name']}' "
                    f"(plan: {plan_type}, contract: {contract_status}, active: {is_active}) "
                    f"for patient {patient_id}"
                )
                
            except Exception as e:
                logger.error(f"Availity eligibility check failed for insurance '{matched_insurance['name']}': {e}", exc_info=True)
                results.append({
                    "insurance": insurance.dict(),
                    "matched_insurance": matched_insurance,
                    "plan_type": plan_type,
                    "contract_status": contract_status,
                    "status": "eligibility_error",
                    "error": str(e),
                })
        
        except Exception as e:
            logger.error(f"Error processing insurance '{insurance.payerName}': {e}", exc_info=True)
            results.append({
                "insurance": insurance.dict(),
                "status": "error",
                "error": str(e),
            })
    
    # Step 8: Save all insurance timelines (preserve history)
    if insurance_timelines:
        try:
            save_result = replace_patient_insurances(patient_id, insurance_timelines)
            logger.info(
                f"Saved {save_result['inserted']} insurance timelines for patient {patient_id} "
                f"(deleted {save_result['deleted']} old records)"
            )
        except Exception as e:
            logger.error(f"Error saving insurance timelines for patient {patient_id}: {e}", exc_info=True)
    
    return {
        "processed": len(results),
        "successful": len([r for r in results if r.get("status") == "success"]),
        "results": results,
        "timelines": insurance_timelines,
    }

