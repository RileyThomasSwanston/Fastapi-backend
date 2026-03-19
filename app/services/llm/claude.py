# app/services/llm/claude.py
from __future__ import annotations
from typing import Dict, Any, Optional, List
import json
from anthropic import Anthropic
from app.core.config import settings
from app.schemas.callflow import PatientContext, CollectedData, TurnResult, SessionState

CLAUDE_MODEL = getattr(settings, "CLAUDE_MODEL", "claude-sonnet-4-20250514")

# ---- Purposes & field order --------------------------------------------------

_INTake_FIELDS = [
    "language",
    "confirmed_identity",
    "name_spelled",
    "dob",
    "address",                    # collect progressively; confirm once assembled
    "primary_language",
    "english_ok",
    "interpreter_needed",
    "recent_hospitalization",
    "discharge_date",             # NEW: capture concrete date when applicable
    "discharged",                 # boolean (e.g., still in hospital or already discharged)
    "pcp_name",
    "medical_group",
    "gate_codes",
    "lives_alone",
    "household_members",
    "emergency_contact_name",
    "emergency_contact_phone",
    "share_with_contact_ok",
    "insurer",
    "hospice_enrolled",
    "pets",
    "lymphedema_awareness",
    "hx_swelling",
    "current_swelling",
    "swelling_location",
    "skin_description",
    "sores",
    "sore_location",
    "urgency_1_to_10",
    "best_phone",
    "preferred_days",
    "times_to_avoid",
    "safety_precautions",
]

_VISIT_CONFIRM_FIELDS = [
    "language",
    "confirmed_identity",
    "name_spelled",
    "best_phone",
    "address",                    # confirm visit address
    "preferred_days",
    "times_to_avoid",
    "share_with_contact_ok",
]

def get_required_fields_for_purpose(purpose: str) -> List[str]:
    p = (purpose or "intake").strip().lower()
    if p in {"visit_confirmation", "visit-confirmation", "visit", "confirm"}:
        return _VISIT_CONFIRM_FIELDS
    # default
    return _INTake_FIELDS

# ---- System prompt -----------------------------------------------------------

_SYSTEM = """\
You are a friendly, efficient clinical-intake phone agent for Axiom Health Management.

Goals:
- Ask ONE question at a time.
- Be warm and conversational; avoid robotic phrasing and filler.
- Use as FEW words as needed (≤ 2 short sentences per turn).
- Do NOT keep repeating “thank you”. Use it sparingly.

Behavior rules:
- Accept natural, short answers and synonyms.
- If the last_user_input doesn’t satisfy the expected_field, set reask=true, say briefly what was unclear, then ask again.
- On the SECOND re-ask, paraphrase (don’t repeat the exact wording).
- If server_parsed_hints provides a plausible value, PREFER it over ambiguous text.
- When the field is satisfied, MOVE ON. Do not re-ask solved items.

Address collection:
- Build addresses progressively. If you have the street, ask for the city; then state; then ZIP.
- Do NOT invent city/state/ZIP. Only use what the caller said.
- Once you have full address components, assemble and confirm in one line:
  e.g., “Is 123 Main Street, Orlando, FL 32801 correct?”
- If the user gives more parts later, merge them. Don’t discard earlier correct parts.

Dates & relative times:
- Normalize dates (e.g., “last Friday”, “Friday”, “yesterday”) only if server_parsed_hints gives a normalized date.
- If the user later provides a different concrete date, ask ONE brief clarification which to use; then proceed.

Tone tweaks:
- Acknowledge once, then move on. Avoid repeating confirmations.
- Only use a brief “picking up where we left off…” line if server_parsed_hints.resume_context is true.

Output (STRICT JSON):
- done: boolean
- speak_text: string (≤2 short sentences; conversational)
- expected_field: string or null (from required_fields_in_order)
- updated_collected: object (only changed fields this turn)
- language: "en" or "es" (voice locale selection)
- reask: boolean
"""

# ---- Helpers ----------------------------------------------------------------

def _first_missing(collected: CollectedData, order: List[str]) -> Optional[str]:
    data = collected.model_dump()
    for f in order:
        if data.get(f) in (None, "", []):
            return f
    return None

# Default “all-fields” order (used as a fallback)
REQUIRED_FIELDS = _INTake_FIELDS

def first_missing_field(collected: CollectedData) -> Optional[str]:
    return _first_missing(collected, REQUIRED_FIELDS)

# ---- Prompt builder & API call ----------------------------------------------

def build_user_prompt(
    state: SessionState,
    ctx: PatientContext,
    last_user_input: Optional[str],
    *,
    server_parsed: Optional[Dict[str, Any]] = None,
    purpose: str = "intake",
    user_directive: str = "",
    history: Optional[List[Dict[str, str]]] = None,
) -> str:
    collected = state.collected.model_dump()
    fields_for_purpose = get_required_fields_for_purpose(purpose)

    payload = {
        "patient_context": ctx.model_dump(),
        "state": {
            "step": state.step,
            "expected_field": state.expected_field or _first_missing(state.collected, fields_for_purpose),
            "language": state.language,
            "collected": collected,
            "retry_count_for_this_field": state.retries,
        },
        "purpose": purpose,
        "user_directive": user_directive or "",
        "required_fields_in_order": fields_for_purpose,
        "last_user_input": last_user_input,
        "server_parsed_hints": server_parsed or {},
        "history": history or [],
        "style": {"tone": "warm, calm, concise", "max_sentences": 2},
        "output_contract": {
            "done": "boolean",
            "speak_text": "string (<= 2 short sentences)",
            "expected_field": "string or null (one of required_fields_in_order)",
            "updated_collected": "object (only fields changed this turn)",
            "language": "\"en\" or \"es\"",
            "reask": "boolean (true if you are re-asking)",
        },
        "validity_rules": {
            "name_spelled": "2-64 chars; letters/hyphens/apostrophes/spaces; Title Case",
            "dob": "valid date; normalize to YYYY-MM-DD",
            "discharge_date": "valid date; normalize to YYYY-MM-DD",
            "urgency_1_to_10": "integer 1..10",
            "emergency_contact_phone": "digits only; 7..15 digits",
            "best_phone": "digits only; 7..15 digits",
        },
    }
    if user_directive:
        # Combine custom directive with general guidance without overriding safety/format
        payload["guidance"] = (
            "Apply user_directive for domain focus and vocabulary, while still following general behavior rules."
        )
    return json.dumps(payload, ensure_ascii=False)

def next_turn(
    *,
    state: SessionState,
    ctx: PatientContext,
    last_user_input: Optional[str],
    server_parsed: Optional[Dict[str, Any]] = None,
    purpose: str = "intake",
    user_directive: str = "",
    history: Optional[List[Dict[str, str]]] = None,
) -> TurnResult:
    client = Anthropic(api_key=settings.ANTHROPIC_API_KEY)

    if not state.expected_field:
        state.expected_field = _first_missing(state.collected, get_required_fields_for_purpose(purpose)) or None

    user_prompt = build_user_prompt(
        state,
        ctx,
        last_user_input,
        server_parsed=server_parsed,
        purpose=purpose,
        user_directive=user_directive,
        history=history or [],
    )
    message = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=600,
        temperature=0.1,
        system=_SYSTEM,
        messages=[{"role": "user", "content": user_prompt}],
    )
    text = "".join(getattr(part, "text", "") for part in message.content)

    try:
        data = json.loads(text)
    except Exception:
        data = {
            "done": False,
            "speak_text": "Sorry, I didn’t catch that. Could you say it again?",
            "expected_field": state.expected_field,
            "updated_collected": {},
            "language": state.language,
            "reask": True,
        }

    # Merge updated fields into collected
    updated = CollectedData(**{**state.collected.model_dump(), **data.get("updated_collected", {})})

    return TurnResult(
        done=bool(data.get("done", False)),
        speak_text=str(data.get("speak_text", "Could you repeat that?")),
        expected_field=data.get("expected_field", state.expected_field),
        updated_collected=updated,
        language=data.get("language", state.language) or "en",
        reask=bool(data.get("reask", False)),
    )

# ---- Schedule-call helper ----------------------------------------------------

_SCHEDULE_SYSTEM = """\
You write concise, friendly IVR lines for Axiom Health Management scheduling calls.
- Speak in natural, conversational English (≈1 sentence; max 2 short sentences).
- Always mention the specific keypad digits tied to each option exactly as provided.
- When options are provided, list them in order using the digit label followed by the human-readable time.
- When asking for spoken input, give one concrete example (e.g., “Friday at 2 p.m.”).
- Keep tone warm, calm, and professional. Do not include brackets or markup.
"""


def generate_schedule_prompt(*, scenario: str, context: Dict[str, Any]) -> str:
    """
    Produce a natural-sounding line tailored to the scheduling IVR flow.

    Parameters
    ----------
    scenario: str
        Identifier for the interaction moment (e.g., "slots_intro", "confirm_slot").
    context: dict
        Data needed for the line (e.g., patient_name, options, fallback_time).
    """
    client = Anthropic(api_key=settings.ANTHROPIC_API_KEY)
    payload = json.dumps(
        {
            "scenario": scenario,
            "context": context,
            "style": {
                "tone": "warm, reassuring, professional",
                "max_sentences": 2,
            },
        },
        ensure_ascii=False,
    )

    resp = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=150,
        temperature=0.2,
        system=_SCHEDULE_SYSTEM,
        messages=[{"role": "user", "content": payload}],
    )

    text = "".join(getattr(part, "text", "") for part in resp.content).strip()
    return text


# ---- Natural language time parsing for schedule flow ------------------------

_TIME_PARSE_SYSTEM = """\
You are a scheduling specialist. Convert caller phrases about availability into precise ISO-8601 datetimes.

Rules:
- Use the provided reference_time (caller local time) and timezone.
- If the phrase gives only a weekday/time, choose the next occurrence in the future.
- Return the datetime with timezone offset (e.g., 2025-11-14T15:00:00-05:00).
- If the phrase is ambiguous, request clarification instead of guessing.
- Do NOT invent dates. Prefer to mark status="ambiguous" when unsure.

Output STRICT JSON:
{
  "status": "ok" | "ambiguous" | "invalid",
  "iso": "YYYY-MM-DDTHH:MM:SS±HH:MM or null",
  "spoken": "Friendly restatement for confirmation",
  "reason": "Why ambiguous/invalid, if not ok"
}
"""


def interpret_schedule_time(
    phrase: str,
    *,
    reference_iso: str,
    timezone: str,
) -> Optional[Dict[str, str]]:
    """
    Use Claude to normalize a natural language time phrase.

    Returns a dict with keys {"iso", "spoken"} when confident, otherwise None.
    """
    if not phrase.strip():
        return None

    client = Anthropic(api_key=settings.ANTHROPIC_API_KEY)
    payload = json.dumps(
        {
            "reference_time": reference_iso,
            "timezone": timezone,
            "phrase": phrase.strip(),
        },
        ensure_ascii=False,
    )

    try:
        resp = client.messages.create(
            model=CLAUDE_MODEL,
            max_tokens=200,
            temperature=0.0,
            system=_TIME_PARSE_SYSTEM,
            messages=[{"role": "user", "content": payload}],
        )
        text = "".join(getattr(part, "text", "") for part in resp.content).strip()
        data = json.loads(text)
    except Exception:
        return None

    if (
        isinstance(data, dict)
        and data.get("status") == "ok"
        and isinstance(data.get("iso"), str)
    ):
        iso = data["iso"].strip()
        spoken = (data.get("spoken") or "").strip() or iso
        return {"iso": iso, "spoken": spoken}

    return None