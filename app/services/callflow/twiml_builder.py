"""
TwiML response builders for callflow.
"""
from typing import Optional, List, Any
from twilio.twiml.voice_response import Gather, VoiceResponse
from app.core.config import settings
from app.services.llm.claude import generate_schedule_prompt
from app.core.logging_config import get_logger

logger = get_logger(__name__)


def gather_lang_code(lang: str) -> str:
    """Get Twilio language code from language string."""
    return "es-US" if lang == "es" else "en-US"


def build_gather_response(
    speak_text: str,
    action_url: str,
    language: str = "en",
    hints: Optional[List[str]] = None,
    timeout: int = 7,
) -> VoiceResponse:
    """
    Build a TwiML Gather response.
    
    Args:
        speak_text: Text to speak
        action_url: URL to POST to after gathering input
        language: Language code (en/es)
        hints: Optional speech hints
        timeout: Timeout in seconds
        
    Returns:
        VoiceResponse with Gather
    """
    vr = VoiceResponse()
    hints = hints or []
    
    g = Gather(
        input="speech dtmf",
        timeout=timeout,
        method="POST",
        action=action_url,
        actionOnEmptyResult=True,
        speech_timeout="auto",
        language=gather_lang_code(language),
        hints=",".join(dict.fromkeys(hints)) if hints else None,
    )
    g.say(speak_text, voice="alice")
    vr.append(g)
    vr.redirect(action_url, method="POST")
    return vr


def build_hangup_response(text: str, language: str = "en") -> VoiceResponse:
    """Build a TwiML response that speaks and hangs up."""
    vr = VoiceResponse()
    vr.say(text, voice="alice")
    vr.hangup()
    return vr


def natural_prompt(
    scenario: str,
    fallback: str,
    *,
    require_digits: Optional[List[str]] = None,
    **context: Any,
) -> str:
    """
    Generate a natural-sounding prompt using Claude, with fallback.
    
    Args:
        scenario: Scenario identifier
        fallback: Fallback text if Claude fails
        require_digits: Required digits that must appear in response
        **context: Context for prompt generation
        
    Returns:
        Generated or fallback prompt text
    """
    require_digits = require_digits or []
    try:
        text = generate_schedule_prompt(scenario=scenario, context=context).strip()
        if not text:
            return fallback
        if require_digits and not all(d in text for d in require_digits):
            return fallback
        return text
    except Exception as exc:
        logger.warning(f"Claude schedule prompt failed ({scenario}): {exc}", exc_info=True)
        return fallback

