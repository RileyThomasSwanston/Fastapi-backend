"""Patient status helpers for the FastAPI (peak) service layer."""

from datetime import datetime, timezone
from sqlalchemy import text
from ...core.database import engine  # same import style as your other routes


_ALLOWED_INSURANCE_AUTO_UPDATE_STATUSES = {
    None,
    "On Hold - Auth Pending",
    "On Hold - Medical History",
    "Decline - Insurance Eligibility",
}


def _fetch_current_patient_status_row(conn, patient_id: int):
    """Return the best current status row, preferring is_active=true."""
    q = text(
        """
        SELECT
            ps.id,
            ps.status_id,
            ps.is_active,
            ps.created_at,
            ps.updated_at,
            s.name AS status_name
        FROM patient_status ps
        JOIN status s ON s.id = ps.status_id
        WHERE ps.patient_id = :pid
        ORDER BY
            ps.is_active DESC,
            ps.updated_at DESC NULLS LAST,
            ps.created_at DESC NULLS LAST,
            ps.id DESC
        LIMIT 1
        """
    )
    return conn.execute(q, {"pid": patient_id}).mappings().first()


def _get_status_id_by_name(conn, status_name: str) -> int:
    row = conn.execute(
        text("SELECT id FROM status WHERE name = :name LIMIT 1"),
        {"name": status_name},
    ).mappings().first()
    if not row:
        raise ValueError(f"Patient Status '{status_name}' not found.")
    return int(row["id"])


def _set_patient_status(conn, patient_id: int, status_name: str) -> None:
    status_id = _get_status_id_by_name(conn, status_name)

    # If already in target status (active or most recent), no-op.
    current = _fetch_current_patient_status_row(conn, patient_id)
    if current and current.get("status_id") == status_id:
        return

    # Deactivate any active statuses
    conn.execute(
        text(
            """
            UPDATE patient_status
            SET is_active = false,
                updated_at = NOW()
            WHERE patient_id = :pid AND is_active = true
            """
        ),
        {"pid": patient_id},
    )

    # Insert a new active status row (set timestamps explicitly; Fluent won't run here)
    conn.execute(
        text(
            """
            INSERT INTO patient_status
                (patient_id, status_id, is_active, created_at, updated_at)
            VALUES
                (:pid, :sid, true, NOW(), NOW())
            """
        ),
        {"pid": patient_id, "sid": status_id},
    )


def _has_active_verified_insurance(conn, patient_id: int, now: datetime) -> bool:
    q = text(
        """
        SELECT 1
        FROM patient_insurance_timeline pit
        WHERE pit.patient_id = :pid
          AND pit.update_at IS NOT NULL
          AND pit.effective_at IS NOT NULL
          AND pit.effective_at <= :now
          AND (pit.end_at IS NULL OR pit.end_at >= :now)
        LIMIT 1
        """
    )
    row = conn.execute(q, {"pid": patient_id, "now": now}).first()
    return row is not None


def update_patient_status_after_insurance_save(conn, patient_id: int) -> dict:
    """
    Insurance Save rule:
      - if NO active+verified insurance -> Decline - Insurance Eligibility
      - else -> On Hold - Medical History

    Guards (conservative):
      - do not overwrite Active
      - do not overwrite Decline-* except Decline - Insurance Eligibility
      - do not downgrade later-stage statuses (only runs for early-stage statuses)
    """
    now = datetime.now(timezone.utc)
    current = _fetch_current_patient_status_row(conn, patient_id)
    current_name = current["status_name"] if current else None

    if current_name == "Active":
        return {"skipped": True, "reason": "patient is Active"}

    if current_name and current_name.startswith("Decline") and current_name != "Decline - Insurance Eligibility":
        return {"skipped": True, "reason": f"patient is in terminal status {current_name}"}

    if current_name not in _ALLOWED_INSURANCE_AUTO_UPDATE_STATUSES:
        return {"skipped": True, "reason": f"status '{current_name}' is beyond Insurance stage"}

    has_verified_active = _has_active_verified_insurance(conn, patient_id, now)
    target = "On Hold - Medical History" if has_verified_active else "Decline - Insurance Eligibility"

    if current_name == target:
        return {"skipped": True, "reason": "already in target status", "status": target}

    _set_patient_status(conn, patient_id, target)
    return {"updated": True, "from": current_name, "to": target}

def fetch_patient_status(patient_id: int) -> dict | None:
    """
    Fetch the latest status for a given patient_id.
    Joins patient_status with status table.
    """
    with engine.begin() as conn:
        row = _fetch_current_patient_status_row(conn, patient_id)

    return {"status_name": row["status_name"]} if row else None

def fetch_latest_status_by_patient_ids(ids: list[int]) -> list[dict]:
    if not ids:
        return []
    q = text(
        """
        SELECT DISTINCT ON (ps.patient_id)
               ps.patient_id,
               ps.status_id,
               ps.is_active,
               ps.updated_at,
               s.name AS status_name
        FROM patient_status ps
        JOIN status s ON s.id = ps.status_id
        WHERE ps.patient_id = ANY(:ids)
        ORDER BY
            ps.patient_id,
            ps.is_active DESC,
            ps.updated_at DESC NULLS LAST,
            ps.created_at DESC NULLS LAST,
            ps.id DESC
        """
    )
    with engine.begin() as conn:
        rows = conn.execute(q, {"ids": ids}).mappings().all()
    return [dict(r) for r in rows]