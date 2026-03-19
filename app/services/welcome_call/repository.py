"""Data access helpers for welcome-call sessions and attempts."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from app.core.database import engine


def _load_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return default


class WelcomeCallRepository:
    """Thin repository around welcome_call_sessions + welcome_call_attempts."""

    JSON_FIELDS = {
        "answers": {},
        "answered_fields": [],
        "pending_fields": [],
        "transcript": [],
        "claude_session": {},
        "metadata_json": {},
    }

    def __init__(self):
        self.engine = engine
        backend = (engine.url.get_backend_name() or "").lower()
        self.is_sqlite = backend.startswith("sqlite")
        self.now_sql = "CURRENT_TIMESTAMP" if self.is_sqlite else "NOW()"

    def _json_expr(self, name: str) -> str:
        if self.is_sqlite:
            return f":{name}"
        return f"CAST(:{name} AS JSONB)"

    def _dump(self, value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    def _bool_literal(self, value: bool) -> str:
        if self.is_sqlite:
            return "1" if value else "0"
        return "TRUE" if value else "FALSE"

    def _bool_param(self, value: bool) -> bool | int:
        return int(bool(value)) if self.is_sqlite else bool(value)

    def _bool_literal(self, value: bool) -> str:
        if self.is_sqlite:
            return "1" if value else "0"
        return "TRUE" if value else "FALSE"

    def _bool_param(self, value: bool) -> bool | int:
        return int(bool(value)) if self.is_sqlite else bool(value)

    def _hydrate(self, row: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(row)
        for field, default in self.JSON_FIELDS.items():
            data[field] = _load_json(data.get(field), default)
        if self.is_sqlite:
            data["resume_required"] = bool(data.get("resume_required", 0))
        return data

    # ---- session queries --------------------------------------------------

    def get_session(self, session_id: int) -> Optional[Dict[str, Any]]:
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    text("SELECT * FROM welcome_call_sessions WHERE id=:sid"),
                    {"sid": session_id},
                )
                .mappings()
                .first()
            )
        return self._hydrate(row) if row else None

    def get_active_session(
        self, *, patient_id: Optional[int], phone: Optional[str]
    ) -> Optional[Dict[str, Any]]:
        clauses = ["status IN ('pending','in_progress','awaiting_resume')"]
        params: Dict[str, Any] = {}
        if phone:
            clauses.append("patient_phone = :phone")
            params["phone"] = phone
        if patient_id:
            clauses.append("patient_id = :pid")
            params["pid"] = patient_id
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT *
                        FROM welcome_call_sessions
                        WHERE {clauses}
                        ORDER BY updated_at DESC
                        LIMIT 1
                        """.format(
                            clauses=" AND ".join(clauses)
                        )
                    ),
                    params,
                )
                .mappings()
                .first()
            )
        return self._hydrate(row) if row else None

    def get_session_by_phone(self, phone: str) -> Optional[Dict[str, Any]]:
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT *
                        FROM welcome_call_sessions
                        WHERE patient_phone = :phone
                        ORDER BY updated_at DESC
                        LIMIT 1
                        """
                    ),
                    {"phone": phone},
                )
                .mappings()
                .first()
            )
        return self._hydrate(row) if row else None

    def get_latest_session_for_patient(self, patient_id: int) -> Optional[Dict[str, Any]]:
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT *
                        FROM welcome_call_sessions
                        WHERE patient_id=:pid
                        ORDER BY updated_at DESC
                        LIMIT 1
                        """
                    ),
                    {"pid": patient_id},
                )
                .mappings()
                .first()
            )
        return self._hydrate(row) if row else None

    def create_session(
        self,
        *,
        patient_id: Optional[int],
        phone: str,
        patient_name: str,
        language: str,
        insurance_id: Optional[str],
        insurance_name: Optional[str],
        answers: Dict[str, Any],
        answered_fields: List[str],
        pending_fields: List[str],
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        metadata = metadata or {}
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        f"""
                        INSERT INTO welcome_call_sessions (
                            patient_id,
                            patient_phone,
                            patient_name,
                            patient_language,
                            insurance_id,
                            insurance_name,
                            status,
                            answers,
                            answered_fields,
                            pending_fields,
                            transcript,
                            metadata_json,
                            resume_required
                        )
                        VALUES (
                            :patient_id,
                            :phone,
                            :patient_name,
                            :language,
                            :insurance_id,
                            :insurance_name,
                            'pending',
                            {self._json_expr("answers")},
                            {self._json_expr("answered")},
                            {self._json_expr("pending")},
                            {self._json_expr("transcript")},
                            {self._json_expr("metadata")},
                            {self._bool_literal(False)}
                        )
                        RETURNING *
                        """
                    ),
                    {
                        "patient_id": patient_id,
                        "phone": phone,
                        "patient_name": patient_name,
                        "language": language or "English",
                        "insurance_id": insurance_id,
                        "insurance_name": insurance_name,
                        "answers": self._dump(answers),
                        "answered": self._dump(answered_fields),
                        "pending": self._dump(pending_fields),
                        "transcript": self._dump([]),
                        "metadata": self._dump(metadata),
                    },
                )
                .mappings()
                .first()
            )
        return self._hydrate(row)

    def update_session(
        self,
        session_id: int,
        *,
        answers: Optional[Dict[str, Any]] = None,
        answered_fields: Optional[List[str]] = None,
        pending_fields: Optional[List[str]] = None,
        transcript: Optional[List[Dict[str, Any]]] = None,
        current_question: Optional[str] = None,
        status: Optional[str] = None,
        resume_required: Optional[bool] = None,
        completed_at: Optional[datetime] = None,
        call_attempts: Optional[int] = None,
        last_call_sid: Optional[str] = None,
        last_call_status: Optional[str] = None,
        last_call_error: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        sets: List[str] = [f"updated_at = {self.now_sql}"]
        params: Dict[str, Any] = {"sid": session_id}

        if answers is not None:
            sets.append(f"answers = {self._json_expr('answers')}")
            params["answers"] = self._dump(answers)
        if answered_fields is not None:
            sets.append(f"answered_fields = {self._json_expr('answered')}")
            params["answered"] = self._dump(answered_fields)
        if pending_fields is not None:
            sets.append(f"pending_fields = {self._json_expr('pending')}")
            params["pending"] = self._dump(pending_fields)
        if transcript is not None:
            sets.append(f"transcript = {self._json_expr('transcript')}")
            params["transcript"] = self._dump(transcript)
        if current_question is not None:
            sets.append("current_question = :current_question")
            params["current_question"] = current_question
        if status is not None:
            sets.append("status = :status")
            params["status"] = status
        if resume_required is not None:
            sets.append("resume_required = :resume_required")
            params["resume_required"] = self._bool_param(resume_required)
        if completed_at is not None:
            sets.append("completed_at = :completed_at")
            params["completed_at"] = completed_at
        if call_attempts is not None:
            sets.append("call_attempts = :call_attempts")
            params["call_attempts"] = call_attempts
        if last_call_sid is not None:
            sets.append("last_call_sid = :last_call_sid")
            params["last_call_sid"] = last_call_sid
        if last_call_status is not None:
            sets.append("last_call_status = :last_call_status")
            params["last_call_status"] = last_call_status
        if last_call_error is not None:
            sets.append("last_call_error = :last_call_error")
            params["last_call_error"] = last_call_error
        if metadata is not None:
            sets.append(f"metadata_json = {self._json_expr('metadata')}")
            params["metadata"] = self._dump(metadata)

        if len(sets) == 1:
            return self.get_session(session_id) or {}

        stmt = f"""
            UPDATE welcome_call_sessions
            SET {', '.join(sets)}
            WHERE id = :sid
            RETURNING *
        """

        with self.engine.begin() as conn:
            row = conn.execute(text(stmt), params).mappings().first()
        return self._hydrate(row) if row else {}

    # ---- attempts --------------------------------------------------------

    def create_attempt(self, session_id: int, attempt_number: int) -> Dict[str, Any]:
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO welcome_call_attempts (
                            session_id,
                            attempt_number,
                            status
                        )
                        VALUES (:sid, :attempt_number, 'queued')
                        RETURNING *
                        """
                    ),
                    {"sid": session_id, "attempt_number": attempt_number},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else {}

    def update_attempt(
        self,
        attempt_id: int,
        *,
        twilio_sid: Optional[str] = None,
        status: Optional[str] = None,
        outcome: Optional[str] = None,
        started_at: Optional[datetime] = None,
        ended_at: Optional[datetime] = None,
        duration_seconds: Optional[int] = None,
        disconnect_reason: Optional[str] = None,
        payload: Optional[Dict[str, Any]] = None,
        transcript: Optional[List[Dict[str, Any]]] = None,
    ) -> Optional[Dict[str, Any]]:
        sets: List[str] = []
        params: Dict[str, Any] = {"aid": attempt_id}

        if twilio_sid is not None:
            sets.append("twilio_sid = :twilio_sid")
            params["twilio_sid"] = twilio_sid
        if status is not None:
            sets.append("status = :status")
            params["status"] = status
        if outcome is not None:
            sets.append("outcome = :outcome")
            params["outcome"] = outcome
        if started_at is not None:
            sets.append("started_at = :started_at")
            params["started_at"] = started_at
        if ended_at is not None:
            sets.append("ended_at = :ended_at")
            params["ended_at"] = ended_at
        if duration_seconds is not None:
            sets.append("duration_seconds = :duration")
            params["duration"] = duration_seconds
        if disconnect_reason is not None:
            sets.append("disconnect_reason = :disconnect_reason")
            params["disconnect_reason"] = disconnect_reason
        if payload is not None:
            sets.append(f"payload = {self._json_expr('payload')}")
            params["payload"] = self._dump(payload)
        if transcript is not None:
            sets.append(f"transcript = {self._json_expr('transcript')}")
            params["transcript"] = self._dump(transcript)

        if not sets:
            return None

        stmt = f"""
            UPDATE welcome_call_attempts
            SET {', '.join(sets)}
            WHERE id = :aid
            RETURNING *
        """
        with self.engine.begin() as conn:
            row = conn.execute(text(stmt), params).mappings().first()
        return dict(row) if row else None

