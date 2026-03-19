"""
Session management service for callflow.
"""
import json
from typing import Optional, Dict, Any
from sqlalchemy import text
from app.core.database import engine
from app.core.logging_config import get_logger
from app.models.session import SessionDict
from app.schemas.callflow import SessionState, CollectedData

logger = get_logger(__name__)


class SessionService:
    """Service for managing call sessions."""
    
    @staticmethod
    def load_session(patient_phone: str) -> Optional[SessionDict]:
        """Load a session by patient phone number."""
        try:
            with engine.begin() as conn:
                row = (
                    conn.execute(
                        text("SELECT * FROM twilio_call_sessions WHERE patient_phone=:p"),
                        {"p": patient_phone},
                    )
                    .mappings()
                    .first()
                )
            return SessionDict(row) if row else None
        except Exception as e:
            logger.error(f"Error loading session for {patient_phone}: {e}")
            return None
    
    @staticmethod
    def create_session(
        patient_phone: str,
        patient_name: Optional[str],
        call_purpose: Optional[str],
        task_prompt: Optional[str],
    ) -> None:
        """Create a new session."""
        try:
            with engine.begin() as conn:
                conn.execute(
                    text(
                        """
                        INSERT INTO twilio_call_sessions
                            (patient_phone, patient_name, current_step, responses, repeat_count, fail_count,
                             expected_field, collected, transcript, needs_resume_preface, call_purpose, task_prompt)
                        VALUES
                            (:ph, :pn, 0, '[]', 0, 0, NULL, '{}'::jsonb, '[]'::jsonb, FALSE, :purpose, :taskp)
                        """
                    ),
                    {
                        "ph": patient_phone,
                        "pn": patient_name,
                        "purpose": call_purpose,
                        "taskp": task_prompt
                    },
                )
        except Exception as e:
            logger.error(f"Error creating session for {patient_phone}: {e}")
            raise
    
    @staticmethod
    def save_state(
        phone: str,
        state: SessionState,
        *,
        final_json: Optional[Dict[str, Any]] = None
    ) -> None:
        """Save session state."""
        try:
            with engine.begin() as conn:
                conn.execute(
                    text(
                        """
                        UPDATE twilio_call_sessions
                        SET current_step=:cs,
                            repeat_count=:rc,
                            fail_count=:fc,
                            expected_field=:ef,
                            collected=:col,
                            transcript=:tran,
                            responses=:resp
                            {final_clause}
                        WHERE patient_phone=:p
                        """.format(
                            final_clause=", final_json=:fj" if final_json is not None else ""
                        )
                    ),
                    {
                        "cs": state.step,
                        "rc": state.retries,
                        "fc": state.fails,
                        "ef": state.expected_field,
                        "col": json.dumps(state.collected.model_dump()),
                        "tran": json.dumps(state.transcript),
                        "resp": json.dumps(
                            [t.get("text") for t in state.transcript if t.get("role") == "user"]
                        ),
                        "fj": json.dumps(final_json) if final_json is not None else None,
                        "p": phone,
                    },
                )
        except Exception as e:
            logger.error(f"Error saving state for {phone}: {e}")
            raise
    
    @staticmethod
    def set_resume_preface_flag(phone: str, value: bool) -> None:
        """Set the resume preface flag for a session."""
        try:
            with engine.begin() as conn:
                conn.execute(
                    text("UPDATE twilio_call_sessions SET needs_resume_preface=:v WHERE patient_phone=:p"),
                    {"v": value, "p": phone},
                )
        except Exception as e:
            logger.error(f"Error setting resume flag for {phone}: {e}")
    
    @staticmethod
    def save_purpose_prompt(
        phone: str,
        purpose: Optional[str],
        task_prompt: Optional[str]
    ) -> None:
        """Save purpose and task prompt for a session."""
        if purpose is None and task_prompt is None:
            return
        
        try:
            with engine.begin() as conn:
                if purpose is not None and task_prompt is not None:
                    conn.execute(
                        text(
                            "UPDATE twilio_call_sessions SET call_purpose=:purpose, task_prompt=:tp WHERE patient_phone=:p"
                        ),
                        {"purpose": purpose, "tp": task_prompt, "p": phone},
                    )
                elif purpose is not None:
                    conn.execute(
                        text("UPDATE twilio_call_sessions SET call_purpose=:purpose WHERE patient_phone=:p"),
                        {"purpose": purpose, "p": phone},
                    )
                else:
                    conn.execute(
                        text("UPDATE twilio_call_sessions SET task_prompt=:tp WHERE patient_phone=:p"),
                        {"tp": task_prompt, "p": phone},
                    )
        except Exception as e:
            logger.error(f"Error saving purpose/prompt for {phone}: {e}")

