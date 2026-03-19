"""
Insurance Matching Service

Matches extracted insurance name to database insurance record and retrieves Availity payer_id.
"""
from typing import Optional, Dict, Any, List
from sqlalchemy import text
from app.core.database import engine
import logging
import re

logger = logging.getLogger(__name__)


def normalize_insurance_name(name: Optional[str]) -> str:
    """Normalize insurance name for matching."""
    if not name:
        return ""
    # Remove special characters, lowercase, strip
    normalized = re.sub(r"[^\w\s]", "", name.lower().strip())
    # Remove common suffixes
    suffixes = ["llc", "inc", "corp", "ltd", "company"]
    for suffix in suffixes:
        if normalized.endswith(suffix):
            normalized = normalized[:-len(suffix)].strip()
    return normalized


async def match_insurance_name(insurance_name: Optional[str]) -> Optional[Dict[str, Any]]:
    """
    Match extracted insurance name to database insurance record.
    
    Uses fuzzy matching to handle variations like:
    - "Humana Medicare Advantage" vs "Humana"
    - "United Health" vs "UnitedHealthcare"
    - "CarePlus" vs "Care Plus"
    
    Args:
        insurance_name: Extracted insurance name from PDF
    
    Returns:
        Dictionary with insurance record: {
            "id": int,
            "name": str,
            "availity_payer_id": str,
            "phone": Optional[str]
        } or None if no match found
    """
    if not insurance_name:
        return None
    
    normalized_name = normalize_insurance_name(insurance_name)
    
    # First try exact match on normalized name
    sql_exact = text("""
        SELECT id, name, availity_payer_id, phone
        FROM insurance
        WHERE LOWER(REPLACE(REPLACE(REPLACE(name, ',', ''), '.', ''), ' ', '')) = :normalized
           OR LOWER(name) = :exact_name
        AND deleted_at IS NULL
        LIMIT 1
    """)
    
    # Then try LIKE match (fuzzy)
    sql_fuzzy = text("""
        SELECT id, name, availity_payer_id, phone
        FROM insurance
        WHERE LOWER(name) LIKE :pattern
        AND deleted_at IS NULL
        ORDER BY 
            CASE 
                WHEN LOWER(name) = :exact_name THEN 1
                WHEN LOWER(name) LIKE :starts_with THEN 2
                ELSE 3
            END
        LIMIT 1
    """)
    
    with engine.begin() as conn:
        # Try exact match first
        params_exact = {
            "normalized": re.sub(r"\s+", "", normalized_name),
            "exact_name": normalized_name
        }
        result = conn.execute(sql_exact, params_exact).mappings().first()
        
        if result:
            return dict(result)
        
        # Try fuzzy match
        params_fuzzy = {
            "pattern": f"%{normalized_name}%",
            "exact_name": normalized_name,
            "starts_with": f"{normalized_name}%"
        }
        result = conn.execute(sql_fuzzy, params_fuzzy).mappings().first()
        
        if result:
            return dict(result)
        
        # Try matching base name (e.g., "Humana" from "Humana Medicare Advantage")
        base_name = normalized_name.split()[0] if normalized_name.split() else ""
        if len(base_name) > 3:  # Only if base name is meaningful
            params_base = {
                "pattern": f"%{base_name}%",
                "exact_name": base_name,
                "starts_with": f"{base_name}%"
            }
            result = conn.execute(sql_fuzzy, params_base).mappings().first()
            if result:
                logger.info(f"Matched insurance '{insurance_name}' to '{result['name']}' using base name")
                return dict(result)
    
    logger.warning(f"No insurance match found for: {insurance_name}")
    return None


async def get_insurance_by_id(insurance_id: int) -> Optional[Dict[str, Any]]:
    """Get insurance record by ID."""
    sql = text("""
        SELECT id, name, availity_payer_id, phone
        FROM insurance
        WHERE id = :insurance_id
        AND deleted_at IS NULL
    """)
    
    with engine.begin() as conn:
        result = conn.execute(sql, {"insurance_id": insurance_id}).mappings().first()
        return dict(result) if result else None

