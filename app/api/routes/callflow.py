# app/api/routes/callflow.py
from __future__ import annotations

import json
import logging
import os
import re
import traceback
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode
from pydantic import BaseModel

from fastapi import APIRouter, Query, Request, HTTPException
from fastapi.responses import PlainTextResponse
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from twilio.rest import Client
from twilio.twiml.voice_response import Gather, VoiceResponse
from twilio.base.exceptions import TwilioRestException

from dateutil import parser as dtparser  # ensure installed

from app.core.config import settings
from app.core.database import engine
from app.core.logging_config import get_logger
from app.models.session import SessionDict
from app.models.clinician import ClinicianDict
from app.schemas.callflow import CollectedData, PatientContext, SessionState
from app.services.llm.claude import (
    next_turn,
    first_missing_field,
    get_required_fields_for_purpose,
    generate_schedule_prompt,
    interpret_schedule_time,
)
from app.services.callflow.parsers import (
    parse_yes_no,
    parse_language_code,
    parse_primary_language,
    parse_full_name,
    digits_only,
    normalize_dob,
    parse_relative_date,
    smart_merge_address,
)
from app.services.callflow.session_service import SessionService
from app.services.callflow.twiml_builder import (
    build_gather_response,
    build_hangup_response,
    natural_prompt,
    gather_lang_code,
)
from app.utils.utils import xml_response

router = APIRouter()
__all__ = ["router"]

log = get_logger(__name__)

# initial ask + up to 2 re-asks (second re-ask is rephrased); then end
MAX_REASKS_PER_FIELD = 2

# Default persona used when the caller doesn't provide a custom directive.
DEFAULT_HUMAN_CALL_PROMPT = (
    "Sound like a calm, empathetic care coordinator. Acknowledge each answer, "
    "use natural phrasing, and keep the conversation flowing while collecting the required details. "
    "Always begin by clearly asking whether the caller prefers English or Spanish and wait for that answer before moving on."
)

TWILIO_VOICE = (getattr(settings, "TWILIO_VOICE", None) or "Polly.Joanna-Neural").strip() or "Polly.Joanna-Neural"


def _apply_twilio_voice_defaults() -> None:
    """Ensure every Twilio <Say> uses the configured natural-sounding voice."""
    def _wrap(cls):
        original = cls.say

        def _say(self, *args, **kwargs):
            requested = kwargs.get("voice")
            if not requested or requested == "alice":
                kwargs["voice"] = TWILIO_VOICE
            return original(self, *args, **kwargs)

        cls.say = _say

    for target in (VoiceResponse, Gather):
        _wrap(target)


_apply_twilio_voice_defaults()

# ---------------- utilities ----------------

def _ensure_session_columns() -> None:
    """Adds columns to twilio_call_sessions if missing (cheap no-op otherwise)."""
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                DO $$
                BEGIN
                  IF NOT EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_name='twilio_call_sessions' AND column_name='expected_field'
                  ) THEN
                    ALTER TABLE twilio_call_sessions ADD COLUMN expected_field TEXT;
                  END IF;

                  IF NOT EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_name='twilio_call_sessions' AND column_name='collected'
                  ) THEN
                    ALTER TABLE twilio_call_sessions ADD COLUMN collected JSONB DEFAULT '{}'::jsonb NOT NULL;
                  END IF;

                  IF NOT EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_name='twilio_call_sessions' AND column_name='transcript'
                  ) THEN
                    ALTER TABLE twilio_call_sessions ADD COLUMN transcript JSONB DEFAULT '[]'::jsonb NOT NULL;
                  END IF;

                  IF NOT EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_name='twilio_call_sessions' AND column_name='final_json'
                  ) THEN
                    ALTER TABLE twilio_call_sessions ADD COLUMN final_json JSONB;
                  END IF;

                  IF NOT EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_name='twilio_call_sessions' AND column_name='needs_resume_preface'
                  ) THEN
                    ALTER TABLE twilio_call_sessions ADD COLUMN needs_resume_preface BOOLEAN DEFAULT FALSE;
                  END IF;

                  IF NOT EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_name='twilio_call_sessions' AND column_name='call_purpose'
                  ) THEN
                    ALTER TABLE twilio_call_sessions ADD COLUMN call_purpose TEXT;
                  END IF;

                  IF NOT EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_name='twilio_call_sessions' AND column_name='task_prompt'
                  ) THEN
                    ALTER TABLE twilio_call_sessions ADD COLUMN task_prompt TEXT;
                  END IF;
                  
                  IF NOT EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_name='twilio_call_sessions' AND column_name='available_time'
                  ) THEN
                    ALTER TABLE twilio_call_sessions ADD COLUMN available_time TIMESTAMP NULL;
                  END IF;
                  
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                                    WHERE table_name='twilio_call_sessions' AND column_name='last_call_sid')
                    THEN ALTER TABLE twilio_call_sessions ADD COLUMN last_call_sid TEXT; END IF;

                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                                    WHERE table_name='twilio_call_sessions' AND column_name='last_status')
                    THEN ALTER TABLE twilio_call_sessions ADD COLUMN last_status TEXT; END IF;

                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                                    WHERE table_name='twilio_call_sessions' AND column_name='last_status_at')
                    THEN ALTER TABLE twilio_call_sessions ADD COLUMN last_status_at TIMESTAMPTZ; END IF;

                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                                    WHERE table_name='twilio_call_sessions' AND column_name='last_outcome')
                    THEN ALTER TABLE twilio_call_sessions ADD COLUMN last_outcome TEXT; END IF;
                END$$;
                """
                )
            )
    except OperationalError as e:
        logger = logging.getLogger(__name__)
        logger.warning(
            f"Failed to ensure session columns due to database connection error: {e}. "
            "The application will continue, but some features may not work correctly."
        )
    except Exception as e:
        logger = logging.getLogger(__name__)
        logger.error(
            f"Unexpected error while ensuring session columns: {e}. "
            "The application will continue, but some features may not work correctly."
        )


def _ensure_auto_schedule_table() -> None:
    """Ensure the auto_schedule_sessions table exists."""
    try:
        backend = (engine.url.get_backend_name() or "").lower()
    except Exception:
        backend = ""

    if backend.startswith("sqlite"):
        ddl = """
        CREATE TABLE IF NOT EXISTS auto_schedule_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_phone TEXT NOT NULL,
            phone_digits TEXT NOT NULL UNIQUE,
            patient_name TEXT,
            patient_id INTEGER,
            slots_json TEXT,
            proposed_text TEXT,
            available_time DATETIME,
            last_call_sid TEXT,
            last_status TEXT,
            last_status_at DATETIME,
            last_outcome TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        """
    else:
        ddl = """
        CREATE TABLE IF NOT EXISTS auto_schedule_sessions (
            id SERIAL PRIMARY KEY,
            patient_phone VARCHAR(32) NOT NULL,
            phone_digits VARCHAR(32) NOT NULL UNIQUE,
            patient_name VARCHAR(200),
            patient_id INTEGER,
            slots_json TEXT,
            proposed_text TEXT,
            available_time TIMESTAMPTZ,
            last_call_sid VARCHAR(64),
            last_status VARCHAR(32),
            last_status_at TIMESTAMPTZ,
            last_outcome VARCHAR(64),
            created_at TIMESTAMPTZ DEFAULT NOW(),
            updated_at TIMESTAMPTZ DEFAULT NOW()
        );
        """

    with engine.begin() as conn:
        conn.execute(text(ddl))


def _upsert_auto_schedule_session(
    *,
    patient_phone: str,
    phone_digits: str,
    patient_name: Optional[str] = None,
    patient_id: Optional[int] = None,
    slots: Optional[List[Dict[str, Any]]] = None,
    proposed: Optional[str] = None,
) -> None:
    """Insert or update the auto_schedule_sessions row for a patient."""
    _ensure_auto_schedule_table()
    slots_json = json.dumps(slots) if slots else None
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO auto_schedule_sessions
                    (patient_phone, phone_digits, patient_name, patient_id, slots_json, proposed_text)
                VALUES
                    (:phone, :digits, :name, :pid, :slots_json, :proposed)
                ON CONFLICT (phone_digits) DO UPDATE SET
                    patient_phone = EXCLUDED.patient_phone,
                    patient_name = COALESCE(EXCLUDED.patient_name, auto_schedule_sessions.patient_name),
                    patient_id = COALESCE(EXCLUDED.patient_id, auto_schedule_sessions.patient_id),
                    slots_json = COALESCE(EXCLUDED.slots_json, auto_schedule_sessions.slots_json),
                    proposed_text = COALESCE(EXCLUDED.proposed_text, auto_schedule_sessions.proposed_text),
                    updated_at = NOW()
                """
            ),
            {
                "phone": patient_phone,
                "digits": phone_digits,
                "name": patient_name,
                "pid": patient_id,
                "slots_json": slots_json,
                "proposed": proposed,
            },
        )


def _store_available_time(phone_digits: str, timestamp: datetime) -> None:
    """Persist the confirmed/suggested time for a patient across tables."""
    if not phone_digits or timestamp is None:
        return
    _ensure_auto_schedule_table()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE auto_schedule_sessions
                SET available_time = :t,
                    updated_at = NOW()
                WHERE phone_digits = :d
                """
            ),
            {"t": timestamp, "d": phone_digits},
        )
        conn.execute(
            text(
                """
                UPDATE twilio_call_sessions
                SET available_time = :t
                WHERE regexp_replace(patient_phone, '\D', '', 'g') = :d
                """
            ),
            {"t": timestamp, "d": phone_digits},
        )


def _load_session(patient_phone: str) -> Optional[SessionDict]:
    """Load session - wrapper for backward compatibility."""
    return SessionService.load_session(patient_phone)


def _create_session(
    patient_phone: str,
    patient_name: Optional[str],
    call_purpose: Optional[str],
    task_prompt: Optional[str],
) -> None:
    """Create session - wrapper for backward compatibility."""
    SessionService.create_session(patient_phone, patient_name, call_purpose, task_prompt)


def _safe_json_loads(v: Any, default: Any):
    """Safely parse JSON."""
    if v is None:
        return default
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v)
    except Exception:
        return default


def _save_state(phone: str, state: SessionState, *, final_json: Optional[Dict[str, Any]] = None) -> None:
    """Save state - wrapper for backward compatibility."""
    SessionService.save_state(phone, state, final_json=final_json)


def _set_resume_preface_flag(phone: str, value: bool) -> None:
    """Set resume flag - wrapper for backward compatibility."""
    SessionService.set_resume_preface_flag(phone, value)


def _save_purpose_prompt(phone: str, purpose: Optional[str], task_prompt: Optional[str]) -> None:
    """Save purpose/prompt - wrapper for backward compatibility."""
    SessionService.save_purpose_prompt(phone, purpose, task_prompt)


def _build_next_url(params: Dict[str, Optional[str]]) -> str:
    base = settings.PUBLIC_BASE_URL.rstrip("/")
    qs = urlencode({k: v for k, v in params.items() if v not in (None, "")})
    return f"{base}/api/twilio/call" + (f"?{qs}" if qs else "")


def _rephrase_for_second_reask(original: str, language: str) -> str:
    if language == "es":
        return f"Intentemos de otra manera. {original}"
    return f"Let's try that another way. {original}"


def _farewell(language: str) -> str:
    return (
        "I'm sorry, I'm still having trouble. We'll continue this another time. Goodbye."
        if language == "en"
        else "Lo siento, sigo teniendo dificultades. Continuaremos en otro momento. Adiós."
    )


def _thank_you(language: str) -> str:
    return (
        "Thanks. A coordinator will contact you to confirm your appointment. Goodbye."
        if language == "en"
        else "Gracias. Un coordinador se comunicará con usted para confirmar su cita. Adiós."
    )


def _twiml_debug(vr: VoiceResponse) -> None:
    if os.getenv("TWIML_DEBUG") == "1":
        log.info("Returning TwiML:\n%s", str(vr))


# ---------------- server-side parsing & normalization ----------------
# Note: Parsing functions moved to app.services.callflow.parsers
# Keeping aliases for backward compatibility

def _autoparse_for_field(
    expected_field: Optional[str],
    user_input: str,
    ctx: PatientContext,
    current_collected: CollectedData,
    call_language: str,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Return (updated_fields, server_parsed_hints) to bias Claude and/or skip LLM if confident."""
    updated: Dict[str, Any] = {}
    hints: Dict[str, Any] = {}
    if not expected_field:
        return updated, hints

    t = (user_input or "").strip()

    if expected_field == "language":
        guess = parse_language_code(t)
        if guess:
            updated["language"] = guess
            hints["language_guess"] = guess

    elif expected_field == "primary_language":
        pl = parse_primary_language(t, call_language)
        if pl:
            updated["primary_language"] = pl
            hints["primary_language_guess"] = pl

    elif expected_field == "english_ok":
        yn = parse_yes_no(t)
        if yn is not None:
            updated["english_ok"] = yn
            hints["english_ok_guess"] = yn

    elif expected_field == "interpreter_needed":
        yn = parse_yes_no(t)
        if yn is not None:
            updated["interpreter_needed"] = yn
            hints["interpreter_needed_guess"] = yn

    elif expected_field == "confirmed_identity":
        yn = parse_yes_no(t)
        if yn is not None:
            updated["confirmed_identity"] = yn
            hints["confirmed_identity_guess"] = yn

    elif expected_field == "name_spelled":
        name = parse_full_name(t)
        if not name and ctx.name:
            yn = parse_yes_no(t)
            if yn:
                updated["name_spelled"] = ctx.name
                hints["name_guess"] = ctx.name
        elif name:
            name = " ".join(part.title() for part in name.split())
            updated["name_spelled"] = name
            hints["name_guess"] = name

    elif expected_field == "dob":
        dob = normalize_dob(t)
        if dob:
            updated["dob"] = dob
            hints["dob_guess"] = dob

    elif expected_field == "discharge_date":
        dd = parse_relative_date(t)
        if dd:
            updated["discharge_date"] = dd
            hints["discharge_date_guess"] = dd

    elif expected_field in {"best_phone", "emergency_contact_phone"}:
        digits = digits_only(t)
        if digits and 7 <= len(digits) <= 15:
            updated[expected_field] = digits
            hints[f"{expected_field}_guess"] = digits

    elif expected_field == "address":
        if t:
            merged = smart_merge_address(current_collected.address, t)
            updated["address"] = merged
            hints["address_guess"] = merged

    return updated, hints

def _limit_history(transcript: List[Dict[str, str]], keep_last: int = 20) -> List[Dict[str, str]]:
    if not transcript:
        return []
    return transcript[-keep_last:]


# ---------------- public endpoints ----------------

@router.get("/health")
async def health_check():
    return {"message": "The app is running...."}


@router.get("/sessions")
def list_sessions():
    with engine.begin() as conn:
        rows = conn.execute(text("SELECT * FROM twilio_call_sessions ORDER BY created_at DESC"))
        return [dict(r) for r in rows.mappings()]


@router.get("/insurance")
async def insurance_endpoint(
    *,
    patient_id: Optional[int] = Query(None),
    name: Optional[str] = Query(None),
    dob: Optional[date] = Query(None),
    member_id: Optional[str] = Query(None),
    insurance_id: Optional[int] = Query(None),
    insurance_name: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> List[Dict[str, Any]]:
    from app.services.availity.patient_search import query_patients_for_270
    return query_patients_for_270(
        patient_id=patient_id,
        name=name,
        dob=dob,
        member_id=member_id,
        insurance_id=insurance_id,
        insurance_name=insurance_name,
        limit=limit,
        offset=offset,
    )


@router.post("/twilio/call")
async def handle_call(request: Request):
    try:
        _ensure_session_columns()

        # Query params
        name = request.query_params.get("name", "Patient")
        referrer = request.query_params.get("referrer", "your provider")
        address = request.query_params.get("address")
        dob = request.query_params.get("dob")
        insurer = request.query_params.get("insurer")
        member_id = request.query_params.get("member_id")
        patient_id = request.query_params.get("patient_id")
        lang = request.query_params.get("lang", "en")
        purpose_param = request.query_params.get("purpose")  # e.g., "visit_confirmation" | "intake"
        task_prompt_param = request.query_params.get("task_prompt")

        # Twilio POST body
        form = await request.form()
        from_num = form.get("From", "") or ""
        to_num = form.get("To", "") or ""
        patient_phone = to_num if to_num else from_num

        # Canonical absolute callback URL
        next_url = _build_next_url(
            {
                "name": name,
                "referrer": referrer,
                "address": address,
                "dob": dob,
                "insurer": insurer,
                "member_id": member_id,
                "patient_id": patient_id,
                "lang": lang,
                "purpose": purpose_param,
                "task_prompt": task_prompt_param,
            }
        )

        # Load/create session
        session = _load_session(patient_phone)
        if not session:
            _create_session(patient_phone, name, purpose_param, task_prompt_param)
            vr = VoiceResponse()
            intro = (
                f"This is Axiom Health Management. We received a referral"
                f"{f' from {referrer}' if referrer else ''}. "
                "We’re calling to help with your care."
            )
            vr.say(intro, voice="alice")
            vr.pause(length=1)

            gather = Gather(
                input="speech dtmf",
                timeout=7,
                method="POST",
                action=next_url,
                actionOnEmptyResult=True,
                speech_timeout="auto",
                language=gather_lang_code(lang),
                hints="English,Spanish",
            )
            gather.say(
                "Before we continue, would you like to speak in English or Spanish?",
                voice="alice",
            )
            vr.append(gather)
            vr.redirect(next_url, method="POST")
            _twiml_debug(vr)
            return xml_response(str(vr))

        # If new purpose/prompt arrive mid-call, persist them
        if purpose_param or task_prompt_param:
            _save_purpose_prompt(patient_phone, purpose_param, task_prompt_param)

        # State/context
        collected_raw = _safe_json_loads(session.get("collected"), {})
        transcript_raw = _safe_json_loads(session.get("transcript"), [])
        needs_resume_preface = bool(session.get("needs_resume_preface"))
        call_purpose = (purpose_param or session.get("call_purpose") or "intake").strip().lower()
        task_prompt = task_prompt_param or session.get("task_prompt") or ""

        ctx = PatientContext(
            patient_id=int(patient_id) if (patient_id and str(patient_id).isdigit()) else None,
            name=name or session.get("patient_name"),
            referrer=referrer,
            phone=patient_phone,
            address=address,
            dob=dob,
            insurer=insurer,
            member_id=member_id,
        )

        state = SessionState(
            patient_phone=patient_phone,
            expected_field=session.get("expected_field"),
            step=int(session.get("current_step") or 0),
            retries=int(session.get("repeat_count") or 0),
            fails=int(session.get("fail_count") or 0),
            language=(lang or "en"),
            collected=CollectedData(**collected_raw) if isinstance(collected_raw, dict) else CollectedData(),
            transcript=transcript_raw if isinstance(transcript_raw, list) else [],
        )

        # Input from Twilio
        user_input = (form.get("Digits") or form.get("SpeechResult") or "").strip()

        # Ensure target field based on purpose
        if not state.expected_field:
            fields_for_purpose = get_required_fields_for_purpose(call_purpose)
            for f in fields_for_purpose:
                if getattr(state.collected, f, None) in (None, "", []):
                    state.expected_field = f
                    break
            if not state.expected_field:
                state.expected_field = first_missing_field(state.collected)

        # Server-side convenience parsing (flexible & progressive)
        server_updates, server_hints = _autoparse_for_field(
            state.expected_field, user_input, ctx, state.collected, state.language
        )
        if server_updates:
            state.collected = CollectedData(**{**state.collected.model_dump(), **server_updates})
            fields_for_purpose = get_required_fields_for_purpose(call_purpose)
            next_field = None
            for f in fields_for_purpose:
                if getattr(state.collected, f, None) in (None, "", []):
                    next_field = f
                    break
            if next_field and next_field != state.expected_field:
                state.expected_field = next_field
                state.retries = 0

        prev_field = state.expected_field

        # Resume hint only after real prior hangup
        resume_hint = False
        if needs_resume_preface and not user_input:
            resume_hint = True
            state.retries = 0
            _set_resume_preface_flag(patient_phone, False)

        # LLM turn with history/purpose/prompt
        try:
            history = _limit_history(state.transcript, keep_last=20)
            server_hints = {**server_hints, "resume_context": resume_hint} if server_hints else {"resume_context": resume_hint}
            turn = next_turn(
                state=state,
                ctx=ctx,
                last_user_input=(user_input or None),
                server_parsed=server_hints,
                purpose=call_purpose,
                user_directive=task_prompt,
                history=history,
            )
        except Exception as exc:
            log.error("Claude turn failed for %s: %s", patient_phone, exc, exc_info=True)
            state.fails += 1
            _save_state(patient_phone, state)
            vr = VoiceResponse()
            msg = (
                "Sorry, we hit a technical issue. We’ll try again later. Goodbye."
                if state.language == "en"
                else "Lo siento, hubo un problema técnico. Intentaremos más tarde. Adiós."
            )
            vr.say(msg, voice="alice")
            vr.hangup()
            _twiml_debug(vr)
            return xml_response(str(vr))

        speak_text = turn.speak_text
        new_field = turn.expected_field or prev_field

        # Per-field retry logic
        if new_field != prev_field:
            state.retries = 0
        else:
            if (not user_input) or turn.reask:
                state.retries += 1
                state.fails += 1
                if state.retries == 2:
                    speak_text = _rephrase_for_second_reask(speak_text, state.language)
            else:
                state.retries = 0

        # Transcript
        if user_input:
            state.transcript.append({"role": "user", "text": user_input})
        state.transcript.append({"role": "ai", "text": speak_text})

        # Merge & advance
        state.collected = turn.updated_collected
        state.expected_field = new_field
        state.language = turn.language or state.language
        state.step += 1

        # Max re-asks
        if state.retries > MAX_REASKS_PER_FIELD:
            state.retries = 0
            _save_state(patient_phone, state)
            _set_resume_preface_flag(patient_phone, True)
            vr = VoiceResponse()
            vr.say(_farewell(state.language), voice="alice")
            vr.hangup()
            _twiml_debug(vr)
            return xml_response(str(vr))

        # Done?
        if turn.done:
            final_json = state.collected.model_dump()
            _save_state(patient_phone, state, final_json=final_json)
            _set_resume_preface_flag(patient_phone, False)
            vr = VoiceResponse()
            vr.say(_thank_you(state.language), voice="alice")
            vr.hangup()
            _twiml_debug(vr)
            return xml_response(str(vr))

        # Persist progress
        _save_state(patient_phone, state)

        # Build Gather TwiML — conversational pacing, speech timeout, hints
        hints = ["English", "Spanish", "Yes", "No", "Friday", "yesterday"]
        if ctx.name:
            hints.extend([w for w in re.split(r"\s+", ctx.name) if w])
        vr = build_gather_response(
            speak_text=speak_text,
            action_url=next_url,
            language=state.language,
            hints=hints,
            timeout=7,
        )
        _twiml_debug(vr)
        return xml_response(str(vr))

    except Exception:
        log.error("🚨 ERROR in /twilio/call:\n%s", traceback.format_exc())
        return PlainTextResponse(
            content="""
                <Response>
                <Say voice="alice">We hit a system error. Our team has been notified. Goodbye.</Say>
                <Hangup/>
                </Response>
                """.strip(),
            status_code=200,
            media_type="application/xml",
        )

def _abs(path: str, **qs) -> str:
    base = settings.PUBLIC_BASE_URL.rstrip("/")
    if not path.startswith("/"):
        path = "/" + path
    q = urlencode({k: v for k, v in qs.items() if v not in (None, "")})
    return f"{base}{path}" + (f"?{q}" if q else "")

def _digits(s: str) -> str:
    """Extract digits from string - wrapper for backward compatibility."""
    result = digits_only(s or "")
    return result or ""

@router.post("/twilio/status")
async def twilio_status(req: Request):
    _ensure_session_columns()
    form = await req.form()
    call_sid = (form.get("CallSid") or "").strip()
    call_status = (form.get("CallStatus") or "").strip()  # queued, ringing, in-progress, completed, busy, failed, no-answer, canceled
    to_raw = form.get("To") or ""
    from_raw = form.get("From") or ""
    phone_digits = _digits(to_raw) or _digits(from_raw)

    if not call_sid:
        return PlainTextResponse("missing CallSid", status_code=400)

    _update_status_by_sid(call_sid, call_status, phone_digits=phone_digits)
    return PlainTextResponse("ok", status_code=200)

@router.post("/twilio/voice/incoming")
async def handle_incoming(_: Request):
    vr = VoiceResponse()
    vr.say("Hello. Thank you for calling Axiom Health. Goodbye.", voice="alice")
    vr.hangup()
    _twiml_debug(vr)
    return xml_response(str(vr))


@router.post("/test-call")
def test_call(to: str):
    client = Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)
    call = client.calls.create(
        to=to,
        from_=settings.TWILIO_PHONE_NUMBER,
        url=f"{settings.PUBLIC_BASE_URL}/api/twilio/call?name=Test",
    )
    return {"message": "Call initiated", "sid": call.sid}


# --- helper (new) -------------------------------------------------------------
def _set_outcome_by_sid(call_sid: str | None, outcome: str) -> None:
    """Record business outcome for the most recent call by its Twilio SID."""
    if not call_sid:
        return
    _ensure_auto_schedule_table()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE auto_schedule_sessions
                SET last_outcome = :o,
                    last_status_at = NOW(),
                    updated_at = NOW()
                WHERE last_call_sid = :sid
                """
            ),
            {"o": outcome, "sid": call_sid},
        )
        conn.execute(
            text("""
                UPDATE twilio_call_sessions
                SET last_outcome = :o, last_status_at = NOW()
                WHERE last_call_sid = :sid
            """),
            {"o": outcome, "sid": call_sid},
        )


_STATUS_TO_OUTCOME = {
    "busy": "patient_busy",
    "failed": "call_failed",
    "canceled": "call_cancelled",
    "no-answer": "patient_no_answer",
}


def _update_status_by_sid(
    call_sid: str,
    call_status: str,
    *,
    phone_digits: Optional[str] = None,
) -> None:
    """
    Persist Twilio status updates and derive an outcome for missed calls.
    """
    if not call_sid:
        return

    normalized_status = (call_status or "").strip().lower() or None
    digits = _digits(phone_digits) if phone_digits else None
    mapped_outcome = _STATUS_TO_OUTCOME.get(normalized_status)

    _ensure_auto_schedule_table()
    with engine.begin() as conn:
        auto_result = conn.execute(
            text(
                """
                UPDATE auto_schedule_sessions
                SET
                    last_call_sid = COALESCE(last_call_sid, :sid),
                    last_status = COALESCE(:status, last_status),
                    last_status_at = NOW(),
                    last_outcome = CASE
                        WHEN :outcome IS NULL THEN last_outcome
                        WHEN last_outcome IS NULL THEN :outcome
                        ELSE last_outcome
                    END,
                    updated_at = NOW()
                WHERE last_call_sid = :sid
                   OR (:digits IS NOT NULL AND phone_digits = :digits)
                """
            ),
            {
                "sid": call_sid,
                "status": normalized_status,
                "outcome": mapped_outcome,
                "digits": digits,
            },
        )
        twilio_result = conn.execute(
            text(
                """
                UPDATE twilio_call_sessions
                SET
                    last_call_sid = COALESCE(last_call_sid, :sid),
                    last_status = COALESCE(:status, last_status),
                    last_status_at = NOW(),
                    last_outcome = CASE
                        WHEN :outcome IS NULL THEN last_outcome
                        WHEN last_outcome IS NULL THEN :outcome
                        ELSE last_outcome
                    END
                WHERE last_call_sid = :sid
                   OR (:digits IS NOT NULL AND regexp_replace(patient_phone, '\D', '', 'g') = :digits)
                """
            ),
            {
                "sid": call_sid,
                "status": normalized_status,
                "outcome": mapped_outcome,
                "digits": digits,
            },
        )

    if (auto_result.rowcount or 0) + (twilio_result.rowcount or 0) == 0:
        log.warning(
            "Twilio status update received for SID %s but no session row was updated.",
            call_sid,
        )


# --- UPDATED: /auto-schedule-call --------------------------------------------
@router.post("/auto-schedule-call")
async def Auto_Schedule_call(req: Request):
    """
    Body (new):
      {
        "phone": "+14075550123",           # or "to"
        "slots": [                         # optional (max 3 recommended)
          {"start": "2025-10-22T09:00:00-04:00", "end": "2025-10-22T11:00:00-04:00"},
          {"start": "2025-10-22T13:00:00-04:00", "end": "2025-10-22T15:00:00-04:00"}
        ],
        "proposed": "Monday at 10 AM"      # optional fallback when no slots
      }

    Returns: { message, sid, status_url }
    """
    import base64, json
    from urllib.parse import urlencode

    _ensure_auto_schedule_table()
    body = await req.json()

    # CHANGED: accept either "phone" or legacy "to"
    to = body.get("phone") or body.get("to")
    if not to:
        return PlainTextResponse(
            content=json.dumps({"error": "Missing 'phone' (or 'to')"}),
            status_code=400,
            media_type="application/json",
        )
    phone_digits = _digits(to)
    if not phone_digits:
        return PlainTextResponse(
            content=json.dumps({"error": "Phone number is invalid"}),
            status_code=400,
            media_type="application/json",
        )

    patient_name = (
        (body.get("patient_name") or body.get("patientName") or body.get("name") or "").strip()
        or None
    )
    patient_id_raw = body.get("patient_id", body.get("patientId"))
    try:
        patient_id = int(patient_id_raw) if patient_id_raw is not None else None
    except (TypeError, ValueError):
        patient_id = None

    # NEW: optional concrete slots (front end sends top 2–3)
    slots = body.get("slots") or []
    # keep URL short — cap to 3
    slots = (slots or [])[:3]

    # Fallback single proposed phrase (kept for backward compat)
    proposed = (body.get("proposed") or "Monday at 10 AM").strip()
    _upsert_auto_schedule_session(
        patient_phone=to,
        phone_digits=phone_digits,
        patient_name=patient_name,
        patient_id=patient_id,
        slots=slots,
        proposed=proposed,
    )

    # Build IVR URL query
    if slots:
        # encode slots as urlsafe base64 JSON so Twilio posts will keep them
        slots_b64 = base64.urlsafe_b64encode(json.dumps(slots).encode()).decode()
        qs = urlencode({"slots": slots_b64})
    else:
        qs = urlencode({"proposed": proposed})

    client = Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)

    call = client.calls.create(
        to=to,
        from_=settings.TWILIO_PHONE_NUMBER,
        url=f"{settings.PUBLIC_BASE_URL.rstrip('/')}/api/twilio/schedule_call?{qs}",
        method="POST",
        status_callback=f"{settings.PUBLIC_BASE_URL.rstrip('/')}/api/twilio/status",
        status_callback_event=["initiated", "ringing", "answered", "completed"],
        status_callback_method="POST",
    )

    # Seed SID and initial status on the session row for this phone
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE auto_schedule_sessions
                SET last_call_sid = :sid,
                    last_status   = 'initiated',
                    last_status_at = NOW(),
                    last_outcome = NULL,
                    updated_at = NOW()
                WHERE phone_digits = :d
                """
            ),
            {"sid": call.sid, "d": phone_digits},
        )
        conn.execute(
            text("""
                UPDATE twilio_call_sessions
                SET last_call_sid = :sid,
                    last_status   = 'initiated',
                    last_status_at = NOW(),
                    last_outcome = NULL
                WHERE regexp_replace(patient_phone, '\D', '', 'g') = :d
            """),
            {"sid": call.sid, "d": phone_digits},
        )

    return {
        "message": "Call initiated",
        "sid": call.sid,
        "status_url": f"{settings.PUBLIC_BASE_URL.rstrip('/')}/api/calls/{call.sid}/status",
    }

# --- UPDATED: /twilio/schedule_call (IVR) ------------------------------------
@router.api_route("/twilio/schedule_call", methods=["GET", "POST"])
async def schedule_call(request: Request):
    """
    New Flow when `slots` are provided:
      - Read up to 3 options: "Press 1 for …, press 2 for …, press 3 for …, or press 9 to suggest another time."
      - If 1..3: store that slot's start in available_time, outcome='confirmed'.
      - If 9: capture speech, parse and store, outcome='suggested_time_captured'.

    Fallback (legacy) when no `slots` param:
      - Use single `proposed` phrase (your previous DTMF flow).
    """
    import base64, json
    from dateutil import parser as dtparser

    _ensure_auto_schedule_table()

    form = await request.form()
    raw_phone = form.get("To") or form.get("From") or ""
    phone_digits = _digits(raw_phone)

    # Inputs
    proposed_text = (request.query_params.get("proposed") or "").strip()
    slots_b64 = request.query_params.get("slots")  # NEW
    pending_b64 = request.query_params.get("pending")
    digits = (form.get("Digits") or "").strip()
    stage = request.query_params.get("stage")
    speech_raw = form.get("SpeechResult")
    speech = (speech_raw or "").strip()
    speech_attempted = speech_raw is not None
    call_sid = form.get("CallSid", "")

    if not phone_digits:
        vr = VoiceResponse(); vr.say("Missing phone.", voice="alice"); vr.hangup()
        return xml_response(str(vr))

    # Verify session exists
    with engine.begin() as conn:
        session_row = (
            conn.execute(
                text(
                    """
                    SELECT patient_name
                    FROM auto_schedule_sessions
                    WHERE phone_digits = :d
                    """
                ),
                {"d": phone_digits},
            )
            .mappings()
            .first()
        )
        if not session_row:
            session_row = (
                conn.execute(
                    text(
                        """
                        SELECT patient_name
                        FROM twilio_call_sessions
                        WHERE regexp_replace(patient_phone, '\D', '', 'g') = :d
                        """
                    ),
                    {"d": phone_digits},
                )
                .mappings()
                .first()
            )
    if not session_row:
        vr = VoiceResponse()
        vr.say("Sorry, we could not find your session. Please try again later.", voice="alice")
        vr.hangup()
        return xml_response(str(vr))
    patient_name = session_row.get("patient_name")

    # Helpers -----------------------------------------------------------------
    try:
        call_tz = ZoneInfo(getattr(settings, "DEFAULT_TIMEZONE", "America/New_York") or "UTC")
    except Exception:
        call_tz = timezone.utc
    tz_name = getattr(call_tz, "key", None) or getattr(call_tz, "zone", None) or "UTC"
    reference_now = datetime.now(call_tz)

    def _action_url(extra: Optional[Dict[str, str]] = None) -> str:
        params: Dict[str, str] = {}
        if slots_b64:
            params["slots"] = slots_b64
        elif proposed_text:
            params["proposed"] = proposed_text
        if extra:
            for k, v in extra.items():
                if v not in (None, ""):
                    params[k] = v
        qs = urlencode(params)
        return _abs("/api/twilio/schedule_call" + (f"?{qs}" if qs else ""))

    def _say_time(iso_str: str) -> str:
        try:
            ts = dtparser.parse(iso_str)
            return ts.strftime("%A %B %d at %I:%M %p")
        except Exception:
            return iso_str

    def _encode_pending(data: Dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode()

    def _parse_spoken_time(phrase: str, origin_tag: str) -> Optional[Dict[str, Any]]:
        if not phrase:
            return None

        ai_guess = interpret_schedule_time(
            phrase,
            reference_iso=reference_now.isoformat(),
            timezone=tz_name,
        )
        candidates: List[Tuple[str, str]] = []
        if ai_guess:
            candidates.append((ai_guess.get("iso", ""), ai_guess.get("spoken", "")))

        try:
            parsed = dtparser.parse(
                phrase,
                fuzzy=True,
                default=reference_now,
            )
        except Exception:
            parsed = None

        if parsed:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=call_tz)
            candidates.append((parsed.isoformat(), parsed.strftime("%A %B %d at %I:%M %p")))

        for iso_val, spoken in candidates:
            if not iso_val:
                continue
            try:
                ts = dtparser.parse(iso_val)
            except Exception:
                continue
            pretty = spoken or _say_time(ts.isoformat())
            return {
                "iso": ts.isoformat(),
                "pretty": pretty,
                "origin": origin_tag,
            }

        return None

    # Decode slots if present
    slots: List[Dict[str, Any]] = []
    if slots_b64:
        try:
            padding = "=" * (-len(slots_b64) % 4)
            slots = json.loads(base64.urlsafe_b64decode(slots_b64 + padding).decode())
            # normalize to list of dicts with start/end
            slots = [{"start": s["start"], "end": s.get("end")} for s in slots][:3]
        except Exception:
            slots = []

    pending_time: Optional[Dict[str, Any]] = None
    if pending_b64:
        try:
            padding = "=" * (-len(pending_b64) % 4)
            pending_time = json.loads(base64.urlsafe_b64decode(pending_b64 + padding).decode())
        except Exception:
            pending_time = None

    # If we attempted speech but got nothing back, re-prompt instead of restarting menu
    if (
        (stage == "speech" or speech_attempted)
        and speech == ""
        and not digits
        and pending_time is None
    ):
        vr = VoiceResponse()
        g = Gather(
            input="speech",
            timeout=10,
            method="POST",
            action=_action_url({"stage": "speech"}),
            speech_timeout="auto",
            language="en-US",
            actionOnEmptyResult=True,
        )
        fallback_text = "I didn't catch that. Please say a date and time that works for you. For example, Friday at 2 p.m."
        scenario = "slots_request_new_time" if slots else "proposed_request_new_time"
        g.say(
            natural_prompt(
                scenario,
                fallback_text,
                patient_name=patient_name,
                hint_example="Friday at 2 p.m.",
            ),
            voice="alice",
        )
        vr.append(g)
        vr.say("Sorry, I didn't hear anything. We'll try again later. Goodbye.", voice="alice")
        _set_outcome_by_sid(call_sid, "no_input_or_invalid")
        vr.hangup()
        return xml_response(str(vr))

    # ------------------------- BRANCH A: multiple slots -----------------------
    if pending_time:
        pending_iso = pending_time.get("iso")
        pending_pretty = pending_time.get("pretty") or (_say_time(pending_iso) if pending_iso else None)
        pending_origin = pending_time.get("origin", "speech")

        def _confirm_prompt_text() -> str:
            fallback_confirm = (
                f"I noted {pending_pretty or 'that time'}. Is that correct? "
                "Press 1 for yes, or press 2 to share a different time."
            )
            return natural_prompt(
                "pending_confirm_question",
                fallback_confirm,
                require_digits=["1", "2"],
                patient_name=patient_name,
                noted_time=pending_pretty or "that time",
            )

        if not digits and not speech:
            vr = VoiceResponse()
            g = Gather(
                input="speech dtmf",
                timeout=6,
                method="POST",
                action=_action_url({"pending": pending_b64, "stage": "confirm"}),
                speech_timeout="auto",
                language="en-US",
                actionOnEmptyResult=True,
            )
            g.say(_confirm_prompt_text(), voice="alice")
            vr.append(g)
            vr.say("Sorry, I didn’t hear anything. We’ll try again later. Goodbye.", voice="alice")
            _set_outcome_by_sid(call_sid, "no_input_or_invalid")
            vr.hangup()
            return xml_response(str(vr))

        yes_no = parse_yes_no(speech) if speech else None
        if digits == "1" or yes_no is True:
            if not pending_iso:
                digits = ""  # force re-ask below
            else:
                try:
                    ts = dtparser.parse(pending_iso)
                    if ts is not None and ts.tzinfo is None:
                        ts = ts.replace(tzinfo=call_tz)
                except Exception:
                    ts = None
                if ts is None:
                    speech = ""  # fall through to re-ask for new time
                else:
                    _store_available_time(phone_digits, ts)
                    outcome = "suggested_time_captured"
                    _set_outcome_by_sid(call_sid, outcome)
                    vr = VoiceResponse()
                    noted = pending_pretty or _say_time(ts.isoformat())
                    final_text = natural_prompt(
                        "pending_confirmed",
                        f"Thank you. I noted {noted}. We will get back to you soon.",
                        patient_name=patient_name,
                        noted_time=noted,
                        origin=pending_origin,
                    )
                    vr.say(final_text, voice="alice")
                    vr.hangup()
                    return xml_response(str(vr))

        if digits == "2" or yes_no is False:
            vr = VoiceResponse()
            g = Gather(
                input="speech",
                timeout=10,
                method="POST",
                action=_action_url({"stage": "speech"}),
                speech_timeout="auto",
                language="en-US",
                actionOnEmptyResult=True,
            )
            fallback_text = "Please say a date and time that works for you. For example, Friday at 2 p.m."
            scenario = "slots_request_new_time" if slots else "proposed_request_new_time"
            g.say(
                natural_prompt(
                    scenario,
                    fallback_text,
                    patient_name=patient_name,
                    hint_example="Friday at 2 p.m.",
                ),
                voice="alice",
            )
            vr.append(g)
            vr.say("Sorry, I didn't hear any time. We'll try again later. Goodbye.", voice="alice")
            _set_outcome_by_sid(call_sid, "no_input_or_invalid")
            vr.hangup()
            return xml_response(str(vr))

        if speech:
            parsed = _parse_spoken_time(speech, origin_tag=pending_origin or "speech")
            if parsed:
                new_pending = {
                    "iso": parsed["iso"],
                    "pretty": parsed["pretty"],
                    "origin": parsed["origin"],
                }
                new_pending_b64 = _encode_pending(new_pending)
                vr = VoiceResponse()
                g = Gather(
                    input="speech dtmf",
                    timeout=6,
                    method="POST",
                    action=_action_url({"pending": new_pending_b64, "stage": "confirm"}),
                    speech_timeout="auto",
                    language="en-US",
                    actionOnEmptyResult=True,
                )
                g.say(
                    natural_prompt(
                        "pending_confirm_question",
                        f"I noted {parsed['pretty']}. Is that correct? Press 1 for yes, or press 2 to share a different time.",
                        require_digits=["1", "2"],
                        patient_name=patient_name,
                        noted_time=parsed["pretty"],
                    ),
                    voice="alice",
                )
                vr.append(g)
                vr.say("Sorry, I didn’t hear anything. We’ll try again later. Goodbye.", voice="alice")
                _set_outcome_by_sid(call_sid, "no_input_or_invalid")
                vr.hangup()
                return xml_response(str(vr))

        # Invalid input; re-ask confirmation
        vr = VoiceResponse()
        g = Gather(
            input="speech dtmf",
            timeout=6,
            method="POST",
            action=_action_url({"pending": pending_b64, "stage": "confirm"}),
            speech_timeout="auto",
            language="en-US",
            actionOnEmptyResult=True,
        )
        g.say(_confirm_prompt_text(), voice="alice")
        vr.append(g)
        vr.say("We'll try again later. Goodbye.", voice="alice")
        _set_outcome_by_sid(call_sid, "no_input_or_invalid")
        vr.hangup()
        return xml_response(str(vr))

    # ------------------------- BRANCH A: multiple slots -----------------------
    if slots:
        prompt_options = [
            {"digit": str(i), "time": _say_time(s["start"])}
            for i, s in enumerate(slots, start=1)
        ]

        if not digits and not speech:
            vr = VoiceResponse()
            g = Gather(input="dtmf", num_digits=1, timeout=6, method="POST", action=_action_url())

            fallback_intro = (
                "Hi, this is a call from Axiom Health Management. "
                "We’re calling to confirm your evaluation appointment. "
            )
            fallback_choices = [
                f"Press {opt['digit']} if you are available on {opt['time']}."
                for opt in prompt_options
            ]
            fallback_choices.append("Or press 9 if you would like to suggest another time.")
            fallback_prompt = fallback_intro + " ".join(fallback_choices)

            prompt_text = natural_prompt(
                "slots_intro",
                fallback_prompt,
                require_digits=[opt["digit"] for opt in prompt_options] + ["9"],
                patient_name=patient_name,
                options=prompt_options,
                alternate_digit="9",
            )

            g.say(prompt_text, voice="alice")
            vr.append(g)
            vr.say("Sorry, I didn’t hear anything. We’ll try again later. Goodbye.", voice="alice")
            _set_outcome_by_sid(call_sid, "no_input_or_invalid")
            vr.hangup()
            return xml_response(str(vr))

        if digits:
            # 1..len(slots) -> confirm selection; 9 -> go to speech capture
            if digits in {"1", "2", "3"} and (1 <= int(digits) <= len(slots)):
                chosen = slots[int(digits) - 1]
                try:
                    ts = dtparser.parse(chosen["start"])
                    if ts is not None and ts.tzinfo is None:
                        ts = ts.replace(tzinfo=call_tz)
                except Exception:
                    ts = None
                if ts is None:
                    # fallback to voice if we somehow failed to parse
                    vr = VoiceResponse()
                    g = Gather(
                        input="speech",
                        timeout=10,
                        method="POST",
                        action=_action_url({"stage": "speech"}),
                        speech_timeout="auto",
                        language="en-US",
                        actionOnEmptyResult=True,
                    )
                    prompt_text = natural_prompt(
                        "slot_parse_fallback",
                        "I couldn't read that time. Please say a date and time that works for you.",
                        patient_name=patient_name,
                        hint_example="Friday at 2 p.m.",
                    )
                    g.say(prompt_text, voice="alice")
                    vr.append(g)
                    vr.say("We'll try again later. Goodbye.", voice="alice")
                    _set_outcome_by_sid(call_sid, "no_input_or_invalid")
                    vr.hangup()
                    return xml_response(str(vr))

                _store_available_time(phone_digits, ts)

                chosen_time_pretty = _say_time(chosen["start"])
                _set_outcome_by_sid(call_sid, "confirmed")
                vr = VoiceResponse()
                confirm_text = natural_prompt(
                    "confirm_slot",
                    f"Thank you. Your appointment for {chosen_time_pretty} is confirmed. Goodbye.",
                    patient_name=patient_name,
                    chosen_time=chosen_time_pretty,
                )
                vr.say(confirm_text, voice="alice")
                vr.hangup()
                return xml_response(str(vr))

            if digits == "9":
                # go to speech capture
                vr = VoiceResponse()
                g = Gather(
                    input="speech",
                    timeout=10,
                    method="POST",
                    action=_action_url({"stage": "speech"}),
                    speech_timeout="auto",
                    language="en-US",
                    actionOnEmptyResult=True,
                )
                prompt_text = natural_prompt(
                    "slots_request_new_time",
                    "Please say a date and time that works for you. For example, Friday at 2 p.m.",
                    patient_name=patient_name,
                    hint_example="Friday at 2 p.m.",
                    alternate_digit="9",
                )
                g.say(prompt_text, voice="alice")
                vr.append(g)
                vr.say("Sorry, I didn't hear any time. We'll try again later. Goodbye.", voice="alice")
                _set_outcome_by_sid(call_sid, "no_input_or_invalid")
                vr.hangup()
                return xml_response(str(vr))

            # invalid key -> re-ask once
            vr = VoiceResponse()
            g = Gather(input="dtmf", num_digits=1, timeout=6, method="POST", action=_action_url())
            prompt_text = natural_prompt(
                "slots_invalid_choice",
                "Sorry, that wasn't a valid choice. Please try again.",
                require_digits=[opt["digit"] for opt in prompt_options] + ["9"],
                patient_name=patient_name,
            )
            g.say(prompt_text, voice="alice")
            vr.append(g)
            vr.say("We'll try again later. Goodbye.", voice="alice")
            _set_outcome_by_sid(call_sid, "no_input_or_invalid")
            vr.hangup()
            return xml_response(str(vr))

        # Speech path (user dictated a new time)
        if speech:
            try:
                ts = dtparser.parse(speech, fuzzy=True)
            except Exception:
                ts = None

            if ts is None:
                vr = VoiceResponse()
                g = Gather(
                    input="speech",
                    timeout=10,
                    method="POST",
                action=_action_url({"stage": "speech"}),
                    speech_timeout="auto",
                    language="en-US",
                    actionOnEmptyResult=True,
                )
                prompt_text = natural_prompt(
                    "slots_retry_speech",
                    "Sorry, I couldn't understand that. Please say it again, like Friday at 2 p.m.",
                    patient_name=patient_name,
                    hint_example="Friday at 2 p.m.",
                )
                g.say(prompt_text, voice="alice")
                vr.append(g)
                vr.say("We'll try again later. Goodbye.", voice="alice")
                _set_outcome_by_sid(call_sid, "no_input_or_invalid")
                vr.hangup()
                return xml_response(str(vr))

            noted_time = ts.strftime("%A %B %d at %I:%M %p")
            pending_payload = {
                "iso": ts.isoformat(),
                "pretty": noted_time,
                "origin": "slots_speech",
            }
            pending_next = _encode_pending(pending_payload)
            vr = VoiceResponse()
            g = Gather(
                input="speech dtmf",
                timeout=6,
                method="POST",
                action=_action_url({"pending": pending_next, "stage": "confirm"}),
                speech_timeout="auto",
                language="en-US",
                actionOnEmptyResult=True,
            )
            confirm_prompt = natural_prompt(
                "pending_confirm_question",
                f"I noted {noted_time}. Is that correct? Press 1 for yes, or press 2 to share a different time.",
                require_digits=["1", "2"],
                patient_name=patient_name,
                noted_time=noted_time,
            )
            g.say(confirm_prompt, voice="alice")
            vr.append(g)
            vr.say("Sorry, I didn’t hear anything. We’ll try again later. Goodbye.", voice="alice")
            _set_outcome_by_sid(call_sid, "no_input_or_invalid")
            vr.hangup()
            return xml_response(str(vr))

    # ---------------------- BRANCH B: single proposed phrase ------------------
    # (legacy path you already had)
    # If we get here, there were no slots in the query; reuse your existing flow
    # with minor refactor so both branches behave the same.
    if not digits and not speech:
        vr = VoiceResponse()
        g = Gather(input="dtmf", num_digits=1, timeout=5, method="POST", action=_action_url())

        fallback_prompt = (
            f"Hi, this is a call from Axiom Health Management. "
            f"We’d like to confirm your evaluation appointment for {proposed_text or 'Monday at 10 A M'}. "
            "If you are available, please press 1. "
            "If you would like to suggest another time, please press 2."
        )
        prompt_text = natural_prompt(
            "proposed_intro",
            fallback_prompt,
            require_digits=["1", "2"],
            patient_name=patient_name,
            proposed_time=proposed_text or "Monday at 10 a.m.",
        )
        g.say(prompt_text, voice="alice")

        vr.append(g)
        vr.say("Sorry, I didn’t hear anything. We’ll try again later. Goodbye.", voice="alice")
        _set_outcome_by_sid(call_sid, "no_input_or_invalid")
        vr.hangup()
        return xml_response(str(vr))

    if digits == "1":
        try:
            ts = dtparser.parse(proposed_text or "")
            if ts is not None and ts.tzinfo is None:
                ts = ts.replace(tzinfo=call_tz)
        except Exception:
            ts = None
        if ts is None:
            vr = VoiceResponse()
            g = Gather(
                input="speech",
                timeout=10,
                method="POST",
                action=_action_url({"stage": "speech"}),
                speech_timeout="auto",
                language="en-US",
                actionOnEmptyResult=True,
            )
            g.say("I couldn't read that time. Please say a date and time that works for you.", voice="alice")
            vr.append(g)
            vr.say("We'll try again later. Goodbye.", voice="alice")
            _set_outcome_by_sid(call_sid, "no_input_or_invalid")
            vr.hangup()
            return xml_response(str(vr))

        _store_available_time(phone_digits, ts)
        _set_outcome_by_sid(call_sid, "confirmed")
        vr = VoiceResponse()
        confirm_text = natural_prompt(
            "proposed_confirm",
            f"Thank you. Your appointment for {proposed_text} is confirmed. Goodbye.",
            patient_name=patient_name,
            proposed_time=proposed_text,
        )
        vr.say(confirm_text, voice="alice")
        vr.hangup()
        return xml_response(str(vr))

    if digits == "2":
        vr = VoiceResponse()
        g = Gather(
            input="speech",
            timeout=10,
            method="POST",
            action=_action_url({"stage": "speech"}),
            speech_timeout="auto",
            language="en-US",
            actionOnEmptyResult=True,
        )
        prompt_text = natural_prompt(
            "proposed_request_new_time",
            "Please say a date and time that works for you. For example, Friday at 2 p.m.",
            patient_name=patient_name,
            hint_example="Friday at 2 p.m.",
        )
        g.say(prompt_text, voice="alice")
        vr.append(g)
        vr.say("Sorry, I didn't hear any time. We'll try again later. Goodbye.", voice="alice")
        _set_outcome_by_sid(call_sid, "no_input_or_invalid")
        vr.hangup()
        return xml_response(str(vr))

    # Invalid key -> re-ask once
    if digits:
        vr = VoiceResponse()
        g = Gather(input="dtmf", num_digits=1, timeout=5, method="POST", action=_action_url())
        prompt_text = natural_prompt(
            "proposed_invalid_choice",
            "Sorry, that wasn't a valid choice. Press 1 to confirm, or 2 to suggest a different time.",
            require_digits=["1", "2"],
            patient_name=patient_name,
            proposed_time=proposed_text or "the proposed time",
        )
        g.say(prompt_text, voice="alice")
        vr.append(g)
        vr.say("We'll try again later. Goodbye.", voice="alice")
        _set_outcome_by_sid(call_sid, "no_input_or_invalid")
        vr.hangup()
        return xml_response(str(vr))

    # Speech path (suggest new time)
    if speech:
        try:
            ts = dtparser.parse(speech, fuzzy=True)
        except Exception:
            ts = None

        if ts is None:
            vr = VoiceResponse()
            g = Gather(
                input="speech",
                timeout=10,
                method="POST",
                action=_action_url({"stage": "speech"}),
                speech_timeout="auto",
                language="en-US",
                actionOnEmptyResult=True,
            )
            prompt_text = natural_prompt(
                "proposed_retry_speech",
                "Sorry, I couldn't understand that. Please say it again, like Friday at 2 p.m.",
                patient_name=patient_name,
                hint_example="Friday at 2 p.m.",
            )
            g.say(prompt_text, voice="alice")
            vr.append(g)
            vr.say("We'll try again later. Goodbye.", voice="alice")
            _set_outcome_by_sid(call_sid, "no_input_or_invalid")
            vr.hangup()
            return xml_response(str(vr))

        noted_time = ts.strftime("%A %B %d at %I:%M %p")
        pending_payload = {
            "iso": ts.isoformat(),
            "pretty": noted_time,
            "origin": "proposed_speech",
        }
        pending_next = _encode_pending(pending_payload)
        vr = VoiceResponse()
        g = Gather(
            input="speech dtmf",
            timeout=6,
            method="POST",
            action=_action_url({"pending": pending_next, "stage": "confirm"}),
            speech_timeout="auto",
            language="en-US",
            actionOnEmptyResult=True,
        )
        confirm_prompt = natural_prompt(
            "pending_confirm_question",
            f"I noted {noted_time}. Is that correct? Press 1 for yes, or press 2 to share a different time.",
            require_digits=["1", "2"],
            patient_name=patient_name,
            noted_time=noted_time,
        )
        g.say(confirm_prompt, voice="alice")
        vr.append(g)
        vr.say("Sorry, I didn’t hear anything. We’ll try again later. Goodbye.", voice="alice")
        _set_outcome_by_sid(call_sid, "no_input_or_invalid")
        vr.hangup()
        return xml_response(str(vr))


@router.get("/calls/{sid}/status")
async def get_call_status(sid: str):
    """
    Returns the latest call status/outcome for the given Twilio Call SID.
    Prefers auto_schedule_sessions, falls back to twilio_call_sessions.
    """
    _ensure_auto_schedule_table()
    _ensure_session_columns()

    with engine.begin() as conn:
        row = (
            conn.execute(
                text(
                    """
                    SELECT
                      patient_phone,
                      last_status,
                      last_status_at,
                      last_outcome,
                      available_time
                    FROM auto_schedule_sessions
                    WHERE last_call_sid = :sid
                    ORDER BY last_status_at DESC NULLS LAST
                    LIMIT 1
                    """
                ),
                {"sid": sid},
            )
            .mappings()
            .first()
        )
        if not row:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT
                          patient_phone,
                          last_status,
                          last_status_at,
                          last_outcome,
                          available_time
                        FROM twilio_call_sessions
                        WHERE last_call_sid = :sid
                        ORDER BY last_status_at DESC NULLS LAST
                        LIMIT 1
                        """
                    ),
                    {"sid": sid},
                )
                .mappings()
                .first()
            )

    if not row:
        raise HTTPException(status_code=404, detail="Call not found")

    return {
        "sid": sid,
        "found": True,
        "patient_phone": row.get("patient_phone"),
        "call_status": row.get("last_status"),
        "status_at": row.get("last_status_at").isoformat() if row.get("last_status_at") else None,
        "outcome": row.get("last_outcome"),
        "available_time": row.get("available_time").isoformat() if row.get("available_time") else None,
    }
    
    ######################Send SMS to Patient#########################
    
class SMSPayload(BaseModel):
    patientPhone: str
    clinicianName: str
    availableDate: str

@router.post("/sendMessage")
async def send_message_raw(req: Request):
    """
    Accept both shapes:
      {"patientPhone": "...", "clinicianName": "...", "availableDate": "..."}
    or legacy:
      {"payload": { "patientPhone": "...", "clinicianName": "...", "availableDate": "..." }}
    """
    try:
        body = await req.json()
        # Allow legacy wrapper
        if isinstance(body, dict) and "payload" in body and isinstance(body["payload"], dict):
            body = body["payload"]

        try:
            data = SMSPayload(**body)
        except Exception:
            # Return 400 clearly if fields missing
            raise HTTPException(
                status_code=400,
                detail="Missing required fields: patientPhone, clinicianName, availableDate",
            )

        message = (
            f"Hi, this is Axiom Health Management. We are pleased to inform you that "
            f"you are scheduled for an evaluation meeting with our clinician {data.clinicianName} "
            f"on {data.availableDate}. We look forward to assisting you."
        )

        client = Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)
        sms = client.messages.create(
            body=message,
            from_=settings.TWILIO_PHONE_NUMBER,
            to=data.patientPhone,
        )

        log.info("SMS sent successfully to %s (SID=%s)", data.patientPhone, sms.sid)
        return {"message": "SMS sent successfully", "sid": sms.sid}

    except HTTPException:
        # Preserve 4xx as-is
        raise
    except TwilioRestException as e:
        log.exception("Twilio error")
        # Surface Twilio failures as 502 so you can see the cause
        raise HTTPException(status_code=502, detail=f"Twilio error: {getattr(e, 'msg', str(e))}")
    except Exception as e:
        log.exception("Unexpected error in /sendMessage")
        raise HTTPException(status_code=500, detail="Failed to send SMS")