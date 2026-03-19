
# app/services/peak/insurance.py
from datetime import datetime, timezone
from sqlalchemy import text
from app.core.database import engine
import logging

log = logging.getLogger(__name__)
TABLE = "patient_insurance_timeline"

def replace_patient_insurances(patient_id: int, items: list[dict]) -> dict:
    """
    Atomically replace all insurance rows for a patient_id.
    Deletes existing rows, inserts the provided list.
    """
    # Use datetime.now(timezone.utc) instead of deprecated datetime.utcnow()
    now = datetime.now(timezone.utc)
    
    # Validate and prepare parameters
    params = []
    for i in items:
        try:
            # Ensure required fields are present
            if i.get("insurance_id") is None:
                raise ValueError(f"Missing required field 'insurance_id' in insurance item: {i}")
            if i.get("hierarchy") is None:
                raise ValueError(f"Missing required field 'hierarchy' in insurance item: {i}")
            if i.get("subscriber_id") is None:
                raise ValueError(f"Missing required field 'subscriber_id' in insurance item: {i}")
            if i.get("relationship_with") is None:
                raise ValueError(f"Missing required field 'relationship_with' in insurance item: {i}")
            
            # Handle end_at: if None and column is NOT NULL, use far future date
            # Otherwise, use None (will be NULL in database)
            end_at_value = i.get("end_at")
            if end_at_value is None:
                # Use far future date (year 9999) to represent "no end date" 
                # This handles the case where the database column is NOT NULL
                end_at_value = datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
            
            # Handle effective_at: ensure it's not None (should always have a value)
            effective_at_value = i.get("effective_at")
            if effective_at_value is None:
                # If effective_at is required, use current date as default
                # But this should rarely happen as it's a required field
                log.warning(f"effective_at is None for insurance item, using current date as default")
                effective_at_value = now

            # IMPORTANT: update_at is the *eligibility verification timestamp*.
            # It must be preserved from the UI payload (can be NULL if not verified yet).
            update_at_value = i.get("update_at")
            params.append({
                "patient_id": patient_id,
                "insurance_id": int(i.get("insurance_id")),
                "hierarchy": int(i.get("hierarchy")),
                "subscriber_id": str(i.get("subscriber_id", "")),
                "relationship_with": str(i.get("relationship_with", "")),
                "effective_at": effective_at_value,
                "end_at": end_at_value,  # Use default if None
                "update_at": update_at_value,
            })
        except (ValueError, TypeError) as e:
            log.error(f"Error processing insurance item {i}: {e}")
            raise ValueError(f"Invalid insurance item data: {e}") from e

    delete_sql = text(f"DELETE FROM {TABLE} WHERE patient_id = :patient_id")
    insert_sql = text(f"""
        INSERT INTO {TABLE}
            (patient_id, insurance_id, hierarchy, subscriber_id,
            relationship_with, effective_at, end_at, update_at)
        VALUES
            (:patient_id, :insurance_id, :hierarchy, :subscriber_id,
            :relationship_with, :effective_at, :end_at, :update_at)
    """)

    try:
        with engine.begin() as conn:
            del_res = conn.execute(delete_sql, {"patient_id": patient_id})
            deleted = del_res.rowcount or 0
            if params:
                conn.execute(insert_sql, params)

            # Insurance Save must also update the patient's intake status.
            # Do this inside the same transaction for consistency.
            from app.services.peak.status import update_patient_status_after_insurance_save
            update_patient_status_after_insurance_save(conn, patient_id)
        
        return {"deleted": deleted, "inserted": len(params)}
    except Exception as e:
        log.error(f"Database error replacing insurances for patient {patient_id}: {e}", exc_info=True)
        raise


def list_patient_insurances(patient_id: int) -> list[dict]:
    sql = text(f"""
        SELECT insurance_id, hierarchy, subscriber_id,
            relationship_with, effective_at, end_at, update_at
        FROM {TABLE}
        WHERE patient_id = :patient_id
        ORDER BY hierarchy, effective_at
    """)
    with engine.begin() as conn:
        rows = conn.execute(sql, {"patient_id": patient_id})
        result = []
        for r in rows.mappings():
            row_dict = dict(r)
            # Convert far future date (9999-12-31) back to None for "no end date"
            if row_dict.get("end_at"):
                end_at = row_dict["end_at"]
                if isinstance(end_at, datetime) and end_at.year == 9999:
                    row_dict["end_at"] = None
            result.append(row_dict)
        return result


def upsert_program(*, patient_id: int, program: str | None,
    start_at, status: str | None = None) -> dict:
    """
    Delete all program rows for this patient_id, then insert one new row
    if program/start_at are provided. All in a single transaction.
    """
    with engine.begin() as conn:
        # 1) delete existing rows for this patient
        del_res = conn.execute(
            text("DELETE FROM program WHERE patient_id = :pid"),
            {"pid": patient_id}
        )
        deleted = del_res.rowcount or 0

        # 2) optionally insert a new row (skip insert if nothing to add)
        inserted = 0
        if program is not None or start_at is not None or status is not None:
            conn.execute(
                text("""
                    INSERT INTO program (patient_id, program, start_at, update_at, status)
                    VALUES (:pid, :program, :start_at, NOW(), :status)
                """), 
                {
                    "pid": patient_id,
                    "program": program,
                    "start_at": start_at,   # should be a datetime.date/datetime or ISO string
                    "status": status,
                },
            )
            inserted = 1

    return {"deleted": deleted, "inserted": inserted}

def fetch_patient_program(patient_id: int) -> dict | None:
    with engine.begin() as conn:
        row = conn.execute(
            text("""
            SELECT patient_id, program, start_at, status
            FROM program
            WHERE patient_id = :pid
            """),
            {"pid": patient_id},
        ).mappings().first()
    return dict(row) if row else None


def replace_insurances_and_program(
    patient_id: int,
    insurance_items: list[dict],
    program: str | None = None,
    start_at=None,
    status: str | None = None,
) -> dict:
    """
    Atomically replace both insurances and program in a single transaction.
    This reduces connection usage compared to calling both functions separately.
    """
    from datetime import datetime, timezone
    
    now = datetime.now(timezone.utc)
    
    # Prepare insurance parameters (same logic as replace_patient_insurances)
    params = []
    for i in insurance_items:
        try:
            if i.get("insurance_id") is None:
                raise ValueError(f"Missing required field 'insurance_id' in insurance item: {i}")
            if i.get("hierarchy") is None:
                raise ValueError(f"Missing required field 'hierarchy' in insurance item: {i}")
            if i.get("subscriber_id") is None:
                raise ValueError(f"Missing required field 'subscriber_id' in insurance item: {i}")
            if i.get("relationship_with") is None:
                raise ValueError(f"Missing required field 'relationship_with' in insurance item: {i}")
            
            end_at_value = i.get("end_at")
            if end_at_value is None:
                end_at_value = datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
            
            effective_at_value = i.get("effective_at")
            if effective_at_value is None:
                log.warning(f"effective_at is None for insurance item, using current date as default")
                effective_at_value = now

            # IMPORTANT: update_at is the *eligibility verification timestamp*.
            # It must be preserved from the UI payload (can be NULL if not verified yet).
            update_at_value = i.get("update_at")
            params.append({
                "patient_id": patient_id,
                "insurance_id": int(i.get("insurance_id")),
                "hierarchy": int(i.get("hierarchy")),
                "subscriber_id": str(i.get("subscriber_id", "")),
                "relationship_with": str(i.get("relationship_with", "")),
                "effective_at": effective_at_value,
                "end_at": end_at_value,
                "update_at": update_at_value,
            })
        except (ValueError, TypeError) as e:
            log.error(f"Error processing insurance item {i}: {e}")
            raise ValueError(f"Invalid insurance item data: {e}") from e

    delete_insurance_sql = text(f"DELETE FROM {TABLE} WHERE patient_id = :patient_id")
    insert_insurance_sql = text(f"""
        INSERT INTO {TABLE}
            (patient_id, insurance_id, hierarchy, subscriber_id,
            relationship_with, effective_at, end_at, update_at)
        VALUES
            (:patient_id, :insurance_id, :hierarchy, :subscriber_id,
            :relationship_with, :effective_at, :end_at, :update_at)
    """)
    
    delete_program_sql = text("DELETE FROM program WHERE patient_id = :pid")
    insert_program_sql = text("""
        INSERT INTO program (patient_id, program, start_at, update_at, status)
        VALUES (:pid, :program, :start_at, NOW(), :status)
    """)
    
    try:
        with engine.begin() as conn:
            # Replace insurances
            del_insurance_res = conn.execute(delete_insurance_sql, {"patient_id": patient_id})
            deleted_insurances = del_insurance_res.rowcount or 0
            if params:
                conn.execute(insert_insurance_sql, params)

            # Insurance Save must also update the patient's intake status.
            from app.services.peak.status import update_patient_status_after_insurance_save
            update_patient_status_after_insurance_save(conn, patient_id)
            
            # Replace program (if provided)
            del_program_res = conn.execute(delete_program_sql, {"pid": patient_id})
            deleted_program = del_program_res.rowcount or 0
            inserted_program = 0
            if program is not None or start_at is not None or status is not None:
                conn.execute(insert_program_sql, {
                    "pid": patient_id,
                    "program": program,
                    "start_at": start_at,
                    "status": status,
                })
                inserted_program = 1
        
        return {
            "deleted_insurances": deleted_insurances,
            "inserted_insurances": len(params),
            "deleted_program": deleted_program,
            "inserted_program": inserted_program,
        }
    except Exception as e:
        log.error(f"Database error replacing insurances and program for patient {patient_id}: {e}", exc_info=True)
        raise