from __future__ import annotations

import asyncio
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request, UploadFile, File
from fastapi.responses import PlainTextResponse
from twilio.twiml.voice_response import VoiceResponse

from pydantic import BaseModel, Field
from sqlalchemy import text
from twilio.rest import Client
from twilio.base.exceptions import TwilioRestException

from app.core.config import settings
from app.core.database import engine
from app.schemas.welcome_call import WelcomeCallSessionOut
from app.services.welcome_call.service import WelcomeCallService
from app.utils.utils import xml_response


router = APIRouter()
logger = logging.getLogger(__name__)

# Leave VOICE_NAME empty to rely on the Twilio account's Language Mapping
# (Amazon Polly Salli for en-US, Penelope for es-US, etc.).
# Only an explicit TWILIO_VOICE env var overrides this.
VOICE_NAME = (getattr(settings, "TWILIO_VOICE", None) or "").strip()
BOT_NAME = "Anna"


def _language_code(lang: str) -> str:
    return "es-ES" if (lang or "").startswith("es") else "en-US"


def _build_action(path: str, session_id: int, attempt_id: int) -> str:
    return WelcomeCallService._build_public_url(
        path, session_id=session_id, attempt_id=attempt_id,
    )


_NO_INPUT_PROMPTS = [
    "I'm sorry, I didn't catch that. Could you say that again for me?",
    "I'm still here whenever you're ready. Go ahead.",
]
_NO_INPUT_FAREWELL = (
    "It sounds like now might not be a good time. "
    "I'll have someone reach out to you later. Have a good day. Goodbye."
)

_BAD_CONNECTION_FAREWELL = (
    "It seems like we might have a bad connection. "
    "I'll have someone call you back. Have a good day. Goodbye."
)


def _closing_phrase(language_code: str) -> str:
    if language_code.startswith("es"):
        return "Gracias por su tiempo. Que tenga un excelente día. Adiós."
    return "Thank you for your time today. Have a wonderful day. Bye bye!"


def _ensure_polite_close(message: str, language_code: str) -> str:
    message = (message or "").strip()
    closing = _closing_phrase(language_code)
    if not message:
        return closing

    normalized = message.lower()
    already_polite = any(
        phrase in normalized
        for phrase in [
            "goodbye", "good bye", "bye bye", "bye",
            "have a", "rest of your day", "great day",
            "take care", "gracias", "adios", "adiós", "que tenga",
        ]
    )
    if already_polite:
        return message
    return f"{message} {closing}"


def _escape_for_twiml(text: str) -> str:
    """Normalize output for TwiML; Twilio library handles XML escaping."""
    if not text:
        return ""
    return " ".join(str(text).split())


def _say(target: VoiceResponse, text: str, language: str) -> None:
    """Say text with optional configured voice and safe fallback."""
    kwargs = {"language": language}
    if VOICE_NAME:
        kwargs["voice"] = VOICE_NAME
    target.say(text, **kwargs)


def _twiml_from_agent(session_id: int, attempt_id: int, agent: dict) -> str:
    vr = VoiceResponse()
    language = _language_code(agent.get("language", "en"))
    speak_text = str(agent.get("speak_text") or "").strip()
    if not speak_text:
        speak_text = "Hi, this is Anna from AxiomHealth Management. Is now a good time to talk?"
    end_call = agent.get("end_call", False) or agent.get("call_complete", False)

    if end_call:
        final_text = _escape_for_twiml(_ensure_polite_close(speak_text, language))
        logger.info(
            "welcome-call twiml end_call session=%s attempt=%s text_len=%s voice=%s language=%s",
            session_id,
            attempt_id,
            len(final_text),
            VOICE_NAME or "twilio-default",
            language,
        )
        _say(vr, final_text, language)
        vr.pause(length=3)
        vr.hangup()
        return str(vr)

    safe_text = _escape_for_twiml(speak_text)
    gather = vr.gather(
        input="speech",
        action=_build_action(
            "/api/twilio/welcome-call/gather", session_id, attempt_id,
        ),
        method="POST",
        speech_timeout="auto",
        action_on_empty_result=True,
        timeout=12,
    )
    _say(gather, safe_text, language)
    logger.info(
        (
            "welcome-call twiml gather session=%s attempt=%s text_len=%s "
            "voice=%s language=%s preview=%s"
        ),
        session_id,
        attempt_id,
        len(safe_text),
        VOICE_NAME or "twilio-default",
        language,
        safe_text[:120],
    )
    return str(vr)


# --------------------------------------------------------------------------
# REST endpoints (called by frontend)
# --------------------------------------------------------------------------

@router.get("/welcome-call/session/{session_id}")
def get_welcome_call_session(session_id: int):
    session = WelcomeCallService.get_session_for_ui(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return WelcomeCallSessionOut.from_db(session)


@router.get("/welcome-call/patient/{patient_id}")
def get_welcome_call_for_patient(patient_id: int):
    session = WelcomeCallService.get_session_for_patient(patient_id)
    if not session:
        raise HTTPException(status_code=404, detail="No session")
    return WelcomeCallSessionOut.from_db(session)


# --------------------------------------------------------------------------
# Send Intake Form via SMS
# --------------------------------------------------------------------------

INTAKE_TOKEN_EXPIRY_HOURS = 3
FRONTEND_BASE_URL = (settings.FRONTEND_BASE_URL or "https://qa-axiom-health.web.app").rstrip("/")

class SendIntakeFormRequest(BaseModel):
    patient_id: Optional[int] = Field(default=None, alias="patientId")
    patient_phone: str = Field(alias="patientPhone")
    patient_name: str = Field(alias="patientName")
    patient_language: Optional[str] = Field(default="English", alias="patientLanguage")
    insurance_id: Optional[str] = Field(default=None, alias="insuranceId")
    insurance_name: Optional[str] = Field(default=None, alias="insuranceName")
    initial_answers: Dict[str, Any] = Field(default_factory=dict, alias="initialAnswers")
    metadata: Dict[str, Any] = Field(default_factory=dict)
    sent_by_user_id: Optional[str] = Field(default=None, alias="sentByUserId")
    sent_by_user_name: Optional[str] = Field(default=None, alias="sentByUserName")
    sent_by_user_phone: Optional[str] = Field(default=None, alias="sentByUserPhone")

    class Config:
        populate_by_name = True
        allow_population_by_field_name = True


_INTAKE_SMS_TEMPLATES = {
    "en": (
        "Hi {name}, this is Axiom Health Management. "
        "To help us prepare for your care, we've created a short intake form for you. "
        "Please complete it at your convenience: {link}\n\n"
        "If you have any questions, feel free to call us at {contact_phone}. "
        "Thank you!"
    ),
    "es": (
        "Hola {name}, somos Axiom Health Management. "
        "Para prepararnos para su atención, le pedimos que complete este breve formulario: {link}\n\n"
        "Si tiene preguntas, no dude en llamarnos al {contact_phone}. "
        "¡Gracias!"
    ),
}


def _create_intake_token(
    *,
    session_id: int,
    patient_id: Optional[int],
    patient_phone: str,
    patient_name: str,
    sent_by_user_id: Optional[str],
    sent_by_user_name: Optional[str],
    sent_by_user_phone: Optional[str],
) -> Dict[str, Any]:
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=INTAKE_TOKEN_EXPIRY_HOURS)
    with engine.begin() as conn:
        row = conn.execute(
            text("""
                INSERT INTO intake_form_tokens
                    (token, session_id, patient_id, patient_phone, patient_name,
                     sent_by_user_id, sent_by_user_name, sent_by_user_phone,
                     status, expires_at)
                VALUES
                    (:token, :session_id, :patient_id, :patient_phone, :patient_name,
                     :sent_by_user_id, :sent_by_user_name, :sent_by_user_phone,
                     'pending', :expires_at)
                RETURNING *
            """),
            {
                "token": token,
                "session_id": session_id,
                "patient_id": patient_id,
                "patient_phone": patient_phone,
                "patient_name": patient_name,
                "sent_by_user_id": sent_by_user_id,
                "sent_by_user_name": sent_by_user_name,
                "sent_by_user_phone": sent_by_user_phone,
                "expires_at": expires_at,
            },
        ).mappings().first()
    return dict(row) if row else {}


def _get_token_record(token: str) -> Optional[Dict[str, Any]]:
    with engine.begin() as conn:
        row = conn.execute(
            text("SELECT * FROM intake_form_tokens WHERE token = :token"),
            {"token": token},
        ).mappings().first()
    return dict(row) if row else None


def _validate_token(token_record: Optional[Dict[str, Any]]) -> Optional[str]:
    """Return an error string if token is invalid, else None."""
    if not token_record:
        return "invalid"
    if token_record.get("status") == "submitted":
        return "submitted"
    expires_at = token_record.get("expires_at")
    if expires_at:
        if isinstance(expires_at, str):
            from dateutil import parser as dtparser
            expires_at = dtparser.parse(expires_at)
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) > expires_at:
            return "expired"
    return None


def _generate_presigned_url(client, bucket: str, key: str, expires_in: int = 7 * 24 * 3600) -> str:
    """Generate a presigned GET URL so the frontend can display/download the file without public S3 access."""
    try:
        url = client.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket, "Key": key},
            ExpiresIn=expires_in,
        )
        return url or ""
    except Exception as exc:
        logger.warning("Failed to generate presigned URL for %s: %s", key, exc)
        return f"https://{bucket}.s3.{getattr(settings, 'AWS_REGION', 'us-east-1')}.amazonaws.com/{key}"


@router.post("/welcome-call/send-intake-form")
def send_intake_form(payload: SendIntakeFormRequest):
    if not settings.TWILIO_ACCOUNT_SID or not settings.TWILIO_AUTH_TOKEN:
        raise HTTPException(status_code=500, detail="Twilio is not configured")

    session = WelcomeCallService.ensure_session(
        patient_id=payload.patient_id,
        patient_phone=payload.patient_phone,
        patient_name=payload.patient_name,
        patient_language=payload.patient_language,
        insurance_id=payload.insurance_id,
        insurance_name=payload.insurance_name,
        initial_answers=payload.initial_answers,
        metadata=payload.metadata,
    )

    if session.get("status") != "pending" or session.get("last_call_sid"):
        session = WelcomeCallService.repo.update_session(
            session["id"],
            status="pending",
            last_call_sid=None,
            last_call_status=None,
            last_call_error=None,
            resume_required=False,
        )

    token_record = _create_intake_token(
        session_id=session["id"],
        patient_id=payload.patient_id,
        patient_phone=payload.patient_phone,
        patient_name=payload.patient_name,
        sent_by_user_id=payload.sent_by_user_id,
        sent_by_user_name=payload.sent_by_user_name,
        sent_by_user_phone=payload.sent_by_user_phone,
    )

    intake_url = f"{FRONTEND_BASE_URL}/intake-form/{token_record['token']}"
    contact_phone = payload.sent_by_user_phone or "(555) 000-0000"

    lang_key = "es" if (payload.patient_language or "").lower().startswith("es") else "en"
    message = _INTAKE_SMS_TEMPLATES[lang_key].format(
        name=payload.patient_name,
        link=intake_url,
        contact_phone=contact_phone,
    )

    try:
        client = Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)
        sms = client.messages.create(
            body=message,
            from_=settings.TWILIO_PHONE_NUMBER,
            to=payload.patient_phone,
        )
    except TwilioRestException as exc:
        logger.exception("Failed to send intake form SMS to %s", payload.patient_phone)
        raise HTTPException(
            status_code=502,
            detail=f"Twilio error: {getattr(exc, 'msg', str(exc))}",
        ) from exc

    logger.info(
        "Intake form SMS sent to %s (SID=%s, token=%s)",
        payload.patient_phone, sms.sid, token_record["token"],
    )

    return {
        "message": "Intake form SMS sent successfully",
        "sid": sms.sid,
        "token": token_record["token"],
        "sessionId": session["id"],
        "expiresAt": token_record["expires_at"].isoformat()
        if hasattr(token_record["expires_at"], "isoformat")
        else str(token_record["expires_at"]),
    }


# --------------------------------------------------------------------------
# Patient-facing intake form endpoints (no auth)
# --------------------------------------------------------------------------

@router.get("/welcome-call/intake-form-options")
def get_intake_form_options():
    """Public endpoint returning select options for the intake form."""
    import requests
    try:
        resp = requests.get(
            f"{settings.PEAK_API_BASE}/v1/welcomeCall/getWelcomeCallSelectOptions",
            timeout=10,
        )
        if resp.ok:
            return resp.json()
    except Exception:
        logger.warning("Failed to fetch welcome call options from Legacy-Peak")
    return {
        "bodyParts": [],
        "haveHeardOfLymphedema": [],
        "howYourSkinLook": [],
        "isHavingHospiceCare": [],
        "liveWithWho": [],
        "referredHospitalType": [],
    }


@router.get("/welcome-call/intake-form/{token}")
def get_intake_form(token: str):
    token_record = _get_token_record(token)
    error = _validate_token(token_record)
    if error == "invalid":
        raise HTTPException(status_code=404, detail="This link is invalid.")
    if error == "submitted":
        raise HTTPException(
            status_code=410,
            detail="This form has already been submitted. Thank you!",
        )
    if error == "expired":
        raise HTTPException(
            status_code=410,
            detail="This link has expired. If you still need to complete your intake form, please contact Axiom Health Management.",
        )

    session = WelcomeCallService.repo.get_session(token_record["session_id"])
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")

    metadata = dict(session.get("metadata_json") or {})
    phone_on_file = dict(metadata.get("phoneOnFile") or {})
    insurance_on_file = dict(metadata.get("insurance") or {})
    answers = dict(session.get("answers") or {})

    return {
        "patientName": token_record.get("patient_name") or session.get("patient_name") or "",
        "patientLanguage": session.get("patient_language") or "English",
        "insuranceName": session.get("insurance_name"),
        "answers": answers,
        "contactPhone": token_record.get("sent_by_user_phone") or "",
        "addressOnFile": metadata.get("addressOnFile") or "",
        "phoneOnFile": {
            "primary": phone_on_file.get("primary") or "",
            "home": phone_on_file.get("home") or "",
            "mobile": phone_on_file.get("mobile") or "",
            "work": phone_on_file.get("work") or "",
        },
        "insuranceOnFile": {
            "name": insurance_on_file.get("company")
            or session.get("insurance_name")
            or "",
            "memberId": insurance_on_file.get("memberId") or "",
        },
        "pcpOnFile": {
            "name": metadata.get("pcpName") or answers.get("pcpName") or "",
            "practice": answers.get("pcpPractice") or "",
        },
    }


class IntakeFormSubmitRequest(BaseModel):
    answers: Dict[str, Any]


def _notify_intake_form_completed(
    patient_name: str,
    patient_id: Optional[int],
    sent_by_user_id: Optional[str],
    patient_phone: Optional[str] = None,
    patient_address: Optional[str] = None,
    submitted_at: Optional[datetime] = None,
) -> None:
    """Fire-and-forget: create an alert panel notification in Legacy-Peak for
    the staff member who sent the intake form.  Runs the HTTP call in a
    background thread so the patient response is never delayed."""
    if not sent_by_user_id:
        logger.warning("No sent_by_user_id — skipping intake form notification")
        return
    internal_token = settings.PEAK_INTERNAL_TOKEN
    if not internal_token:
        logger.warning("PEAK_INTERNAL_TOKEN not configured — skipping alert notification")
        return

    # Build structured message parseable by FormattedIntakeFormMessage on the frontend.
    # Format mirrors Initial Evaluation notifications so the same parser approach works.
    submitted_str = (submitted_at or datetime.now(timezone.utc)).strftime("%Y/%m/%d %H:%M")
    message_lines = [
        f"Patient {patient_name} has completed the intake form.",
        f"Submitted: {submitted_str}",
        f"Patient: {patient_name}",
    ]
    if patient_address:
        message_lines.append(f"Address: {patient_address}")
    if patient_phone:
        message_lines.append(f"Phone: {patient_phone}")
    message = "\n".join(message_lines)

    import threading

    def _send(attempt: int = 1, max_attempts: int = 2) -> None:
        import requests as _requests
        url = f"{settings.PEAK_API_BASE}/v1/notifications/internal"
        payload = {
            "userID": str(sent_by_user_id),
            "title": "Intake Form Completed",
            "message": message,
            "entitySchema": "welcome_call_session",
            "entityId": patient_id,
            "parentId": patient_id,
            "parentType": "patient",
        }
        try:
            resp = _requests.post(
                url,
                json=payload,
                headers={"X-Internal-Token": internal_token},
                timeout=10,
            )
            if resp.ok:
                logger.info(
                    "Intake form notification created for user=%s patient=%s",
                    sent_by_user_id, patient_id,
                )
            else:
                logger.error(
                    "Failed to create intake form notification (attempt %d/%d): "
                    "status=%s body=%s | url=%s userID=%s",
                    attempt, max_attempts,
                    resp.status_code, resp.text[:300], url, sent_by_user_id,
                )
                if attempt < max_attempts:
                    import time
                    time.sleep(1)
                    _send(attempt + 1, max_attempts)
        except Exception:
            logger.exception(
                "Error sending intake form notification (attempt %d/%d) "
                "url=%s userID=%s",
                attempt, max_attempts, url, sent_by_user_id,
            )
            if attempt < max_attempts:
                import time
                time.sleep(1)
                _send(attempt + 1, max_attempts)

    threading.Thread(target=_send, daemon=True).start()


@router.post("/welcome-call/intake-form/{token}/submit")
def submit_intake_form(token: str, payload: IntakeFormSubmitRequest):
    token_record = _get_token_record(token)
    error = _validate_token(token_record)
    if error == "invalid":
        raise HTTPException(status_code=404, detail="This link is invalid.")
    if error == "submitted":
        raise HTTPException(
            status_code=410,
            detail="This form has already been submitted. Thank you!",
        )
    if error == "expired":
        raise HTTPException(
            status_code=410,
            detail="This link has expired. If you still need to complete your intake form, please contact Axiom Health Management.",
        )

    session_id = token_record["session_id"]
    answers = payload.answers
    answered_fields = [k for k, v in answers.items() if v not in (None, "", [], {})]

    session = WelcomeCallService.repo.update_session(
        session_id,
        answers=answers,
        answered_fields=answered_fields,
        pending_fields=[],
        status="completed",
        completed_at=datetime.now(timezone.utc),
        resume_required=False,
    )

    now = datetime.now(timezone.utc)
    with engine.begin() as conn:
        conn.execute(
            text("""
                UPDATE intake_form_tokens
                SET status = 'submitted', submitted_at = :now
                WHERE token = :token
            """),
            {"token": token, "now": now},
        )

    logger.info(
        "Intake form submitted for session=%s token=%s patient=%s",
        session_id, token, token_record.get("patient_name"),
    )

    # Fire-and-forget: create alert panel notification for the staff member who sent the form
    _notify_intake_form_completed(
        patient_name=token_record.get("patient_name") or "the patient",
        patient_id=token_record.get("patient_id"),
        sent_by_user_id=token_record.get("sent_by_user_id"),
        patient_phone=token_record.get("patient_phone"),
        patient_address=(session.get("metadata_json") or {}).get("addressOnFile"),
        submitted_at=now,
    )

    return {
        "success": True,
        "sessionId": session_id,
        "patientName": token_record.get("patient_name"),
        "patientId": token_record.get("patient_id"),
        "sentByUserId": token_record.get("sent_by_user_id"),
    }


@router.post("/welcome-call/intake-form/{token}/upload-insurance-card")
async def upload_insurance_card(token: str, file: UploadFile = File(...)):
    """Upload an insurance card image/pdf for the intake form session."""
    token_record = _get_token_record(token)
    error = _validate_token(token_record)
    if error == "invalid":
        raise HTTPException(status_code=404, detail="This link is invalid.")
    if error == "expired":
        raise HTTPException(status_code=410, detail="This link has expired.")

    ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "application/pdf"}
    MAX_BYTES = 10 * 1024 * 1024  # 10 MB

    content_type = file.content_type or ""
    if content_type not in ALLOWED_TYPES:
        raise HTTPException(status_code=400, detail="Unsupported file type. Please upload an image or PDF.")

    file_bytes = await file.read()
    if len(file_bytes) > MAX_BYTES:
        raise HTTPException(status_code=400, detail="File too large. Maximum size is 10 MB.")

    import hashlib, mimetypes
    ext = mimetypes.guess_extension(content_type) or ".bin"
    file_id = f"intake-insurance/{token}/{hashlib.sha1(file_bytes).hexdigest()}{ext}"

    try:
        from app.services.fax_PDF.storage import _s3_client, _can_use_s3
        if _can_use_s3():
            client = _s3_client()
            client.put_object(
                Bucket=settings.S3_BUCKET_NAME,
                Key=file_id,
                Body=file_bytes,
                ContentType=content_type,
            )
            file_url = _generate_presigned_url(client, settings.S3_BUCKET_NAME, file_id)
        else:
            raise HTTPException(status_code=500, detail="File storage not configured.")
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to upload insurance card: %s", exc)
        raise HTTPException(status_code=500, detail="Failed to store file. Please try again.")

    logger.info("Insurance card uploaded for token=%s key=%s", token, file_id)
    return {"url": file_url, "key": file_id}


@router.post("/welcome-call/upload-attachment/{patient_id}")
async def upload_welcome_call_attachment(patient_id: int, file: UploadFile = File(...)):
    """Upload an attachment (insurance card, DL, etc.) for a welcome call session, by authenticated staff."""
    ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "application/pdf"}
    MAX_BYTES = 10 * 1024 * 1024

    content_type = file.content_type or ""
    if content_type not in ALLOWED_TYPES:
        raise HTTPException(status_code=400, detail="Unsupported file type. Please upload an image or PDF.")

    file_bytes = await file.read()
    if len(file_bytes) > MAX_BYTES:
        raise HTTPException(status_code=400, detail="File too large. Maximum size is 10 MB.")

    import hashlib, mimetypes
    ext = mimetypes.guess_extension(content_type) or ".bin"
    file_id = f"welcome-call-attachments/{patient_id}/{hashlib.sha1(file_bytes).hexdigest()}{ext}"

    try:
        from app.services.fax_PDF.storage import _s3_client, _can_use_s3
        if _can_use_s3():
            client = _s3_client()
            client.put_object(
                Bucket=settings.S3_BUCKET_NAME,
                Key=file_id,
                Body=file_bytes,
                ContentType=content_type,
            )
            file_url = _generate_presigned_url(client, settings.S3_BUCKET_NAME, file_id)
        else:
            raise HTTPException(status_code=500, detail="File storage not configured.")
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to upload welcome call attachment: %s", exc)
        raise HTTPException(status_code=500, detail="Failed to store file. Please try again.")

    logger.info("Welcome call attachment uploaded for patient=%s key=%s", patient_id, file_id)
    return {"url": file_url, "key": file_id, "filename": file.filename}


# --------------------------------------------------------------------------
# Twilio webhooks (GET + POST: Twilio may use either when fetching the voice URL)
# --------------------------------------------------------------------------

@router.api_route("/twilio/welcome-call/voice", methods=["GET", "POST"])
async def welcome_call_voice(request: Request):
    session_id = int(request.query_params.get("session_id", 0))
    attempt_id = int(request.query_params.get("attempt_id", 0))
    if not session_id or not attempt_id:
        raise HTTPException(
            status_code=400, detail="Missing session_id or attempt_id",
        )

    form = await request.form() if request.method == "POST" else {}
    if not form and request.method == "GET":
        form = dict(request.query_params)
    call_sid = form.get("CallSid")
    logger.info(
        "welcome-call voice webhook session=%s attempt=%s call_sid=%s method=%s",
        session_id,
        attempt_id,
        call_sid,
        request.method,
    )
    if call_sid:
        WelcomeCallService.repo.update_attempt(
            attempt_id, twilio_sid=call_sid, status="in-progress",
        )

    try:
        result = await asyncio.to_thread(
            WelcomeCallService.run_agent_turn,
            session_id=session_id,
            patient_input=None,
        )
        twiml = _twiml_from_agent(session_id, attempt_id, result["agent"])
    except Exception:
        logger.exception(
            "welcome-call voice agent error session=%s attempt=%s — returning fallback TwiML",
            session_id,
            attempt_id,
        )
        vr = VoiceResponse()
        _say(
            vr,
            "Hi, this is Anna from AxiomHealth Management. "
            "I'm sorry, I'm having a little trouble right now. "
            "Someone will call you back shortly. Have a wonderful day.",
            "en-US",
        )
        vr.hangup()
        return xml_response(str(vr))

    logger.info(
        "welcome-call voice twiml_len=%s session=%s attempt=%s preview=%s",
        len(twiml),
        session_id,
        attempt_id,
        twiml[:220],
    )
    return xml_response(twiml)


@router.api_route("/twilio/welcome-call/gather", methods=["GET", "POST"])
async def welcome_call_gather(request: Request):
    # session_id/attempt_id come from action URL query params
    session_id = int(request.query_params.get("session_id", 0))
    attempt_id = int(request.query_params.get("attempt_id", 0))
    if not session_id or not attempt_id:
        raise HTTPException(
            status_code=400, detail="Missing session_id or attempt_id",
        )

    form = await request.form() if request.method == "POST" else {}
    if not form and request.method == "GET":
        form = dict(request.query_params)
    speech = (
        form.get("SpeechResult")
        or form.get("TranscriptionText")
        or ""
    ).strip()
    logger.info(
        "welcome-call gather input session=%s attempt=%s speech_len=%s",
        session_id,
        attempt_id,
        len(speech),
    )

    if not speech:
        session, attempts, should_end = WelcomeCallService.handle_no_input(
            session_id,
        )
        language = _language_code(
            session.get("patient_language") or "en",
        )
        vr = VoiceResponse()

        if should_end:
            farewell = _BAD_CONNECTION_FAREWELL if attempts > 2 else _NO_INPUT_FAREWELL
            _say(vr, farewell, language)
            vr.pause(length=2)
            vr.hangup()
        else:
            prompt_idx = min(attempts - 1, len(_NO_INPUT_PROMPTS) - 1)
            gather = vr.gather(
                input="speech",
                action=_build_action(
                    "/api/twilio/welcome-call/gather",
                    session_id,
                    attempt_id,
                ),
                method="POST",
                speech_timeout="auto",
                action_on_empty_result=True,
                timeout=10,
            )
            _say(gather, _NO_INPUT_PROMPTS[prompt_idx], language)
        return xml_response(str(vr))

    try:
        result = await asyncio.to_thread(
            WelcomeCallService.run_agent_turn,
            session_id=session_id,
            patient_input=speech,
        )
        twiml = _twiml_from_agent(session_id, attempt_id, result["agent"])
    except Exception:
        logger.exception(
            "welcome-call gather agent error session=%s attempt=%s — returning fallback TwiML",
            session_id,
            attempt_id,
        )
        vr = VoiceResponse()
        gather = vr.gather(
            input="speech",
            action=_build_action(
                "/api/twilio/welcome-call/gather", session_id, attempt_id,
            ),
            method="POST",
            speech_timeout="auto",
            action_on_empty_result=True,
            timeout=10,
        )
        gather.say(
            "I'm sorry, I had a little trouble there. Could you say that one more time for me?",
            voice=VOICE_NAME,
            language="en-US",
        )
        return xml_response(str(vr))

    return xml_response(twiml)


@router.post("/twilio/welcome-call/status")
async def welcome_call_status(request: Request):
    session_id = int(request.query_params.get("session_id", 0))
    attempt_id = int(request.query_params.get("attempt_id", 0))
    if not session_id or not attempt_id:
        raise HTTPException(
            status_code=400, detail="Missing session_id or attempt_id",
        )

    form = await request.form()
    call_sid = form.get("CallSid")
    call_status = (form.get("CallStatus") or "").lower()
    duration = form.get("CallDuration")
    end_reason = form.get("CallEndReason")

    duration_seconds: Optional[int] = None
    if duration:
        try:
            duration_seconds = int(duration)
        except ValueError:
            duration_seconds = None

    WelcomeCallService.record_status_callback(
        session_id=session_id,
        attempt_id=attempt_id,
        call_sid=call_sid or "",
        call_status=call_status or "unknown",
        duration_seconds=duration_seconds,
        end_reason=end_reason,
    )
    return PlainTextResponse("ok")
