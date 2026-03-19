from typing import Optional, List, Dict, Any
from datetime import date
from sqlalchemy import text
from app.core.database import engine
from app.services.availity.edi270_helpers import rel_code, gender_code

def query_patients_for_270(
    *, patient_id: Optional[int] = None, name: Optional[str] = None, dob: Optional[date] = None,
    member_id: Optional[str] = None, insurance_id: Optional[int] = None, insurance_name: Optional[str] = None,
    limit: int = 50, offset: int = 0,
) -> List[Dict[str, Any]]:
    conds = []
    params: Dict[str, Any] = {"limit": limit, "offset": offset}

    if patient_id is not None:
        conds.append("p.id = :patient_id")
        params["patient_id"] = patient_id
    if name:
        conds.append("(LOWER(p.first_name) LIKE :name OR LOWER(p.last_name) LIKE :name)")
        params["name"] = f"%{name.lower()}%"
    if dob:
        conds.append("p.dob::date = :dob")
        params["dob"] = dob
    if member_id:
        conds.append("LOWER(pi.member_id) LIKE :member_id")
        params["member_id"] = f"%{member_id.lower()}%"
    if insurance_id is not None:
        conds.append("i.id = :insurance_id")
        params["insurance_id"] = insurance_id
    if insurance_name:
        conds.append("LOWER(i.name) LIKE :insurance_name")
        params["insurance_name"] = f"%{insurance_name.lower()}%"

    conds.append("i.availity_payer_id IS NOT NULL AND i.availity_payer_id <> ''")
    where_sql = f"WHERE {' AND '.join(conds)}" if conds else ""

    sql = f"""    SELECT
      p.id                AS patient_id,
      p.first_name,
      p.last_name,
      p.dob::date         AS dob,
      p.gender            AS patient_gender,
      pi.member_id,
      pi.relationship_with,
      i.id                AS insurance_id,
      i.name              AS insurance_name,
      i.availity_payer_id AS payer_id,
      i.phone             AS insurance_phone
    FROM patient p
    JOIN patient_insurance pi ON pi.patient_id = p.id
    JOIN insurance i          ON i.id = pi.insurance_id
    {where_sql}
    ORDER BY p.last_name, p.first_name
    LIMIT :limit OFFSET :offset
    """

    with engine.begin() as conn:
        rows = conn.execute(text(sql), params).mappings().all()

    out: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["subscriberRelationshipCode"] = rel_code(d.pop("relationship_with", None))
        d["patientGenderCode"] = gender_code(d.pop("patient_gender", None))
        out.append(d)
    return out
