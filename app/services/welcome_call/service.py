"""Business logic for the welcome-call automation."""
from __future__ import annotations

import logging
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode
from typing import Any, Dict, Optional, Tuple, List

from fastapi import HTTPException
from twilio.rest import Client
from twilio.base.exceptions import TwilioRestException

from app.core.config import settings
from app.services.welcome_call.agent import WelcomeCallAgent
from app.services.welcome_call.constants import (
    FIELD_ORDER,
    get_field_meta,
    initial_pending_fields,
)
from app.services.welcome_call.repository import WelcomeCallRepository

END_REASONS_INELIGIBLE = frozenset({
    "ineligible_hospice",
    "ineligible_medicare_home_health",
})

CALL_IN_PROGRESS_STATUSES = frozenset({
    "pending",
    "in_progress",
    "awaiting_resume",
})

TERMINAL_TWILIO_CALL_STATUSES = frozenset({
    "completed",
    "no-answer",
    "busy",
    "failed",
    "canceled",
})

TERMINAL_SESSION_STATUSES = frozenset({
    "completed",
    "failed",
    "cancelled",
    "canceled",
    "ineligible",
    "callback_scheduled",
    "no_answer",
    "busy",
})

ACTIVE_SESSION_STATUSES = frozenset({
    "pending",
    "initiated",
    "dialing",
    "in_progress",
    "awaiting_patient",
    "collecting",
    "awaiting_resume",
})

logger = logging.getLogger(__name__)


class WelcomeCallService:
    repo = WelcomeCallRepository()
    agent = WelcomeCallAgent()
    MAX_SILENCE_REASKS = 3
    STALE_CALL_TIMEOUT_SECONDS = int(
        getattr(settings, "WELCOME_CALL_STALE_TIMEOUT_SECONDS", 35)
    )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_answers(raw_answers: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        answers: Dict[str, Any] = {}
        for slug in FIELD_ORDER:
            value = (raw_answers or {}).get(slug)
            if value in (None, "", [], {}):
                continue
            answers[slug] = value
        return answers

    @staticmethod
    def _build_public_url(path: str, **params: Any) -> str:
        base = settings.PUBLIC_BASE_URL.rstrip("/")
        query = urlencode({k: v for k, v in params.items() if v is not None})
        return f"{base}{path}" + (f"?{query}" if query else "")

    @classmethod
    def _is_condition_met(cls, field_slug: str, answers: Dict[str, Any]) -> bool:
        field = get_field_meta(field_slug)
        condition = field.get("condition")
        if not condition:
            return True
        condition_field = condition.get("field")
        expected = condition.get("equals")
        if not condition_field:
            return True
        return answers.get(condition_field) == expected

    @classmethod
    def _first_pending_eligible_field(
        cls, answers: Dict[str, Any], pending_fields: List[str]
    ) -> Optional[str]:
        pending_set = set(pending_fields or [])
        for slug in FIELD_ORDER:
            if slug not in pending_set:
                continue
            if cls._is_condition_met(slug, answers):
                return slug
        return None

    @classmethod
    def _render_prompt_for_field(
        cls, field_slug: Optional[str], session: Dict[str, Any]
    ) -> str:
        if not field_slug:
            return ""
        field = get_field_meta(field_slug)
        prompt = str(field.get("prompt") or "").strip()
        if not prompt:
            return ""

        metadata = dict(session.get("metadata_json") or {})
        insurance = metadata.get("insurance") or {}
        phone_on_file = metadata.get("phoneOnFile") or {}
        substitutions = {
            "[address_on_file]": str(metadata.get("addressOnFile") or "the address we have on file"),
            "[phone_on_file]": str(
                phone_on_file.get("primary")
                or phone_on_file.get("mobile")
                or phone_on_file.get("home")
                or "the phone number we have on file"
            ),
            "[insurance_company]": str(insurance.get("company") or "your insurance"),
            "[policy_number]": str(insurance.get("memberId") or "your member ID"),
            "[referral_source]": str(metadata.get("referralSource") or "your referral source"),
            "[company_phone]": str(metadata.get("companyPhone") or "our office"),
        }
        for key, value in substitutions.items():
            prompt = prompt.replace(key, value)
        return prompt

    @classmethod
    def _map_twilio_to_session_status(
        cls, *, twilio_status: str, current_session_status: str
    ) -> str:
        status = (twilio_status or "").strip().lower().replace("_", "-")
        if status == "no-answer":
            return "no_answer"
        if status == "busy":
            return "busy"
        if status == "failed":
            return "failed"
        if status == "canceled":
            return "cancelled"
        if status in ("answered", "in-progress", "queued", "ringing", "initiated"):
            return "in_progress"
        if status == "completed":
            if current_session_status in TERMINAL_SESSION_STATUSES:
                return current_session_status
            return "awaiting_resume"
        return current_session_status or "in_progress"

    @classmethod
    def reconcile_session_state(cls, session: Dict[str, Any]) -> Dict[str, Any]:
        if not session:
            return session

        current_status = str(session.get("status") or "").lower()
        if current_status in TERMINAL_SESSION_STATUSES:
            return session
        if current_status not in ACTIVE_SESSION_STATUSES:
            return session

        metadata = dict(session.get("metadata_json") or {})
        last_call_sid = session.get("last_call_sid")
        twilio_status = None

        if (
            last_call_sid
            and settings.TWILIO_ACCOUNT_SID
            and settings.TWILIO_AUTH_TOKEN
        ):
            try:
                client = Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)
                twilio_call = client.calls(last_call_sid).fetch()
                twilio_status = str(getattr(twilio_call, "status", "") or "").lower()
            except Exception:
                twilio_status = None

        if twilio_status:
            new_status = cls._map_twilio_to_session_status(
                twilio_status=twilio_status,
                current_session_status=current_status,
            )
            if new_status != current_status:
                metadata["state_source"] = "reconcile_twilio"
                metadata["last_reconciled_at"] = datetime.now(timezone.utc).isoformat()
                return cls.repo.update_session(
                    session["id"],
                    status=new_status,
                    last_call_status=twilio_status,
                    resume_required=new_status not in TERMINAL_SESSION_STATUSES,
                    metadata=metadata,
                )

        updated_at = session.get("updated_at")
        is_stale = False
        if isinstance(updated_at, datetime):
            now_utc = datetime.now(timezone.utc)
            updated_utc = (
                updated_at
                if updated_at.tzinfo is not None
                else updated_at.replace(tzinfo=timezone.utc)
            )
            is_stale = now_utc - updated_utc > timedelta(
                seconds=cls.STALE_CALL_TIMEOUT_SECONDS
            )

        if is_stale and last_call_sid and current_status in {"pending", "initiated", "dialing", "in_progress"}:
            metadata["state_source"] = "reconcile_timeout"
            metadata["last_reconciled_at"] = datetime.now(timezone.utc).isoformat()
            metadata["end_reason"] = metadata.get("end_reason") or "webhook_timeout"
            return cls.repo.update_session(
                session["id"],
                status="awaiting_resume",
                resume_required=False,
                metadata=metadata,
            )

        return session

    @classmethod
    def get_session_for_ui(cls, session_id: int) -> Optional[Dict[str, Any]]:
        session = cls.repo.get_session(session_id)
        if not session:
            return None
        return cls.reconcile_session_state(session)

    @classmethod
    def get_session_for_patient(cls, patient_id: int) -> Optional[Dict[str, Any]]:
        session = cls.repo.get_active_session(patient_id=patient_id, phone=None)
        if not session:
            session = cls.repo.get_latest_session_for_patient(patient_id)
        if not session:
            return None
        return cls.reconcile_session_state(session)

    # ------------------------------------------------------------------
    # Session management
    # ------------------------------------------------------------------

    @classmethod
    def ensure_session(
        cls,
        *,
        patient_id: Optional[int],
        patient_phone: str,
        patient_name: str,
        patient_language: Optional[str],
        insurance_id: Optional[str],
        insurance_name: Optional[str],
        initial_answers: Optional[Dict[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        active = cls.repo.get_active_session(
            patient_id=patient_id, phone=patient_phone,
        )
        if active:
            return active

        answers = cls._normalize_answers(initial_answers)
        answered_fields = [slug for slug in FIELD_ORDER if slug in answers]
        pending_fields = initial_pending_fields(answers)

        existing = cls.repo.get_latest_session_for_patient(patient_id) if patient_id else None
        if not existing:
            existing = cls.repo.get_session_by_phone(patient_phone)

        if existing:
            return cls.repo.update_session(
                existing["id"],
                status="pending",
                answers=answers,
                answered_fields=answered_fields,
                pending_fields=pending_fields,
                transcript=[],
                current_question=None,
                resume_required=False,
                completed_at=None,
                call_attempts=0,
                last_call_sid=None,
                last_call_status=None,
                last_call_error=None,
                metadata=metadata or {},
            )

        return cls.repo.create_session(
            patient_id=patient_id,
            phone=patient_phone,
            patient_name=patient_name,
            language=patient_language or "English",
            insurance_id=insurance_id,
            insurance_name=insurance_name,
            answers=answers,
            answered_fields=answered_fields,
            pending_fields=pending_fields,
            metadata=metadata or {},
        )

    # ------------------------------------------------------------------
    # Transcript helpers
    # ------------------------------------------------------------------

    @classmethod
    def _append_transcript(
        cls, session: Dict[str, Any], role: str, text: str,
    ) -> Dict[str, Any]:
        transcript = list(session.get("transcript") or [])
        transcript.append({"role": role, "text": text})
        return cls.repo.update_session(session["id"], transcript=transcript)

    # ------------------------------------------------------------------
    # Core agent turn
    # ------------------------------------------------------------------

    @classmethod
    def run_agent_turn(
        cls,
        *,
        session_id: int,
        patient_input: Optional[str],
    ) -> Dict[str, Any]:
        session = cls.repo.get_session(session_id)
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")

        if patient_input:
            session = cls._append_transcript(session, "patient", patient_input)

        agent_result = cls.agent.run(
            session=session, last_user_input=patient_input,
        )

        # ---- merge field updates into session ----
        answers = dict(session.get("answers") or {})
        answered_fields = list(session.get("answered_fields") or [])
        pending_fields = list(session.get("pending_fields") or [])

        for slug, value in (agent_result.get("field_updates") or {}).items():
            answers[slug] = value
            if slug not in answered_fields:
                answered_fields.append(slug)
            pending_fields = [f for f in pending_fields if f != slug]

        # ---- merge flags ----
        existing_flags: List[str] = list(
            (session.get("metadata_json") or {}).get("flags") or []
        )
        new_flags: List[str] = agent_result.get("flags") or []
        for flag in new_flags:
            if flag not in existing_flags:
                existing_flags.append(flag)

        # ---- determine session status ----
        end_call = agent_result.get("end_call", False)
        call_complete = agent_result.get("call_complete", False)
        end_reason = agent_result.get("end_reason")
        speak_text = str(agent_result.get("speak_text") or "").strip()

        status = session.get("status")
        completed_at = None

        if end_call or call_complete:
            if end_reason in END_REASONS_INELIGIBLE:
                status = "ineligible"
            elif end_reason == "callback_scheduled":
                status = "callback_scheduled"
            elif end_reason == "bad_connection":
                status = "awaiting_resume"
            elif end_reason == "patient_request":
                status = "cancelled"
            else:
                status = "completed"
            completed_at = datetime.now(timezone.utc)

        if not pending_fields and not end_call:
            call_complete = True
            end_call = True
            end_reason = end_reason or "completed"
            status = "completed"
            completed_at = datetime.now(timezone.utc)

        agent_result["end_call"] = end_call
        agent_result["call_complete"] = call_complete
        agent_result["end_reason"] = end_reason

        # Enforce field coverage for existing UI fields.
        if not end_call:
            enforced_next = cls._first_pending_eligible_field(answers, pending_fields)
            if enforced_next:
                agent_result["next_field"] = enforced_next
                if "?" not in speak_text:
                    fallback_prompt = cls._render_prompt_for_field(enforced_next, session)
                    if fallback_prompt:
                        speak_text = f"{speak_text} {fallback_prompt}".strip()
                agent_result["speak_text"] = speak_text

        metadata = dict(session.get("metadata_json") or {})
        metadata["no_input_attempts"] = 0
        metadata["flags"] = existing_flags

        session = cls.repo.update_session(
            session["id"],
            answers=answers,
            answered_fields=answered_fields,
            pending_fields=pending_fields,
            current_question=agent_result.get("next_field"),
            status=status,
            resume_required=not end_call,
            completed_at=completed_at,
            metadata=metadata,
        )

        session = cls._append_transcript(
            session, "assistant", agent_result["speak_text"],
        )

        return {
            "session": session,
            "agent": agent_result,
        }

    # ------------------------------------------------------------------
    # Twilio status callback handling
    # ------------------------------------------------------------------

    @classmethod
    def record_status_callback(
        cls,
        *,
        session_id: int,
        attempt_id: int,
        call_sid: str,
        call_status: str,
        duration_seconds: Optional[int],
        end_reason: Optional[str],
    ) -> Dict[str, Any]:
        status = (call_status or "unknown").strip().lower().replace("_", "-")
        outcome_map = {
            "completed": "completed",
            "no-answer": "no_answer",
            "busy": "busy",
            "failed": "failed",
            "canceled": "cancelled",
        }
        outcome = outcome_map.get(status, status)
        is_terminal_status = status in TERMINAL_TWILIO_CALL_STATUSES

        attempt_updates: Dict[str, Any] = {
            "status": status,
            "outcome": outcome,
            "twilio_sid": call_sid,
            "disconnect_reason": end_reason,
        }
        if duration_seconds is not None:
            attempt_updates["duration_seconds"] = duration_seconds
        if is_terminal_status:
            attempt_updates["ended_at"] = datetime.now(timezone.utc)
        cls.repo.update_attempt(attempt_id, **attempt_updates)

        session = cls.repo.get_session(session_id)
        current_session_status = (session or {}).get("status", "")
        metadata = dict((session or {}).get("metadata_json") or {})
        metadata["last_provider_status"] = status
        metadata["last_status_callback_at"] = datetime.now(timezone.utc).isoformat()
        metadata["state_source"] = "webhook"

        if current_session_status in ("completed", "ineligible", "cancelled"):
            new_status = current_session_status
        elif is_terminal_status and outcome == "no_answer":
            new_status = "no_answer"
        elif is_terminal_status and outcome == "busy":
            new_status = "busy"
        elif is_terminal_status and outcome == "failed":
            new_status = "failed"
        elif is_terminal_status and outcome == "completed":
            if current_session_status in (
                "completed",
                "ineligible",
                "cancelled",
                "callback_scheduled",
            ):
                new_status = current_session_status
            elif current_session_status in CALL_IN_PROGRESS_STATUSES:
                new_status = "awaiting_resume"
            else:
                new_status = current_session_status
        elif status in ("answered", "in-progress"):
            new_status = (
                "in_progress"
                if current_session_status in CALL_IN_PROGRESS_STATUSES
                else current_session_status
            )
        else:
            new_status = current_session_status or "in_progress"

        session = cls.repo.update_session(
            session_id,
            last_call_sid=call_sid,
            last_call_status=status,
            last_call_error=end_reason,
            status=new_status,
            resume_required=new_status not in (
                "completed", "ineligible", "cancelled",
                "no_answer", "busy", "failed",
                "callback_scheduled",
            ),
            metadata=metadata,
        )
        return session

    # ------------------------------------------------------------------
    # No-input (silence) handling
    # ------------------------------------------------------------------

    @classmethod
    def handle_no_input(
        cls, session_id: int,
    ) -> Tuple[Dict[str, Any], int, bool]:
        session = cls.repo.get_session(session_id)
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")

        metadata = dict(session.get("metadata_json") or {})
        attempts = int(metadata.get("no_input_attempts", 0)) + 1
        metadata["no_input_attempts"] = attempts

        should_end = attempts >= cls.MAX_SILENCE_REASKS
        status = None
        resume_required = None
        if should_end:
            status = "awaiting_resume"
            resume_required = True

        session = cls.repo.update_session(
            session_id,
            metadata=metadata,
            status=status,
            resume_required=resume_required,
        )
        return session, attempts, should_end
