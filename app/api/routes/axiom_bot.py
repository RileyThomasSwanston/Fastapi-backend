"""REST endpoints for the Axiom Bot chat agent."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from app.core.config import settings
from app.services.axiom_bot.agent import AxiomBotAgent
from app.services.axiom_bot.repository import AxiomBotRepository

router = APIRouter(prefix="/axiom-bot", tags=["axiom-bot"])
log = logging.getLogger(__name__)

repo = AxiomBotRepository()
agent = AxiomBotAgent()


# ---------------------------------------------------------------------------
# Request / Response schemas
# ---------------------------------------------------------------------------

class ChatRequest(BaseModel):
    message: str
    session_id: Optional[str] = None
    context: Optional[dict] = None


class ChatAction(BaseModel):
    id: str
    label: str
    kind: str
    payload: Dict[str, Any]


class ChatResponse(BaseModel):
    reply: str
    session_id: str
    title: str
    actions: List[ChatAction] = []


class SessionItem(BaseModel):
    session_id: str
    title: str
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class SessionMessages(BaseModel):
    session_id: str
    title: str
    messages: list


async def _resolve_identity(auth_header: str) -> Dict[str, Any]:
    """Resolve authenticated user identity from Vapor profile endpoint."""
    base = settings.PEAK_API_BASE.rstrip("/")
    candidate_urls = []
    for candidate in (f"{base}/v1/users/profile", f"{base}/users/profile"):
        if candidate not in candidate_urls:
            candidate_urls.append(candidate)

    last_status: Optional[int] = None
    async with httpx.AsyncClient(timeout=60) as client:
        resp = None
        for url in candidate_urls:
            try:
                attempt = await client.get(url, headers={"Authorization": auth_header})
                if attempt.status_code == 404:
                    last_status = 404
                    continue
                attempt.raise_for_status()
                resp = attempt
                break
            except httpx.HTTPStatusError as exc:
                last_status = exc.response.status_code
                msg = (
                    f"Failed to resolve authenticated user profile from upstream API. "
                    f"PEAK_API_BASE='{settings.PEAK_API_BASE}', upstream_status={last_status}."
                )
                log.warning("axiom-bot identity resolution: %s", msg)
                raise HTTPException(status_code=502, detail=msg)
            except Exception as e:
                msg = (
                    "Unable to verify user identity from upstream profile service. "
                    f"PEAK_API_BASE='{settings.PEAK_API_BASE}'."
                )
                log.warning("axiom-bot identity resolution error: %s", e, exc_info=True)
                raise HTTPException(status_code=502, detail=msg)

        if resp is None:
            msg = (
                "Profile endpoint not found on upstream API. "
                f"PEAK_API_BASE='{settings.PEAK_API_BASE}'. "
                "Please set a valid PEAK_API_BASE in mcp-server/.env."
            )
            log.warning("axiom-bot identity resolution: %s", msg)
            raise HTTPException(status_code=502, detail=msg)

    data = resp.json()
    user = data.get("user") if isinstance(data, dict) else None
    if not user and isinstance(data, dict):
        payload = data.get("payload")
        if isinstance(payload, dict):
            user = payload.get("user") or payload

    if not isinstance(user, dict):
        user = data if isinstance(data, dict) else {}

    user_id = user.get("id")
    clinician = user.get("clinician") or {}
    clinician_id = clinician.get("id") if isinstance(clinician, dict) else None

    if not user_id:
        raise HTTPException(status_code=401, detail="Unable to identify user from token")

    role_title = (
        ((user.get("roleType") or {}).get("title"))
        if isinstance(user.get("roleType"), dict)
        else None
    )
    user_type = "clinician"
    if role_title and "patient" in str(role_title).lower():
        user_type = "patient"

    return {
        "user_id": str(user_id),
        "clinician_id": clinician_id,
        "user_type": user_type,
    }


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.post("/chat", response_model=ChatResponse)
async def chat(body: ChatRequest, request: Request):
    """Send a message to Axiom Bot and receive a reply."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header:
        raise HTTPException(status_code=401, detail="Authorization header required")

    identity = await _resolve_identity(auth_header)
    user_id = identity["user_id"]
    clinician_id = identity.get("clinician_id")
    user_type = identity.get("user_type", "clinician")

    # Load existing session or create a new one
    session = None
    if body.session_id:
        session = repo.get_session(body.session_id)
        if session and session.get("user_id") != user_id:
            raise HTTPException(
                status_code=403, detail="Session does not belong to this user"
            )

    if not session:
        title = body.message[:80] if body.message else "New Chat"
        session = repo.create_session(
            user_id=user_id,
            clinician_id=clinician_id,
            user_type=user_type,
            title=title,
            context=body.context,
        )

    claude_messages = session.get("messages", [])

    # Persist the user message for display history
    repo.add_display_message(session["id"], "user", body.message)

    try:
        reply_text, updated_messages, actions = await agent.run(
            messages=claude_messages,
            user_message=body.message,
            auth_header=auth_header,
            clinician_id=clinician_id or session.get("clinician_id"),
        )
    except Exception as exc:
        log.error("Agent error: %s", exc, exc_info=True)
        reply_text = "I'm sorry, something went wrong. Please try again."
        updated_messages = claude_messages
        actions = []

    # Persist the bot reply for display history
    repo.add_display_message(session["id"], "bot", reply_text)

    # Save the full Claude message array for context continuity
    repo.update_session(session["session_uuid"], messages=updated_messages)

    return ChatResponse(
        reply=reply_text,
        session_id=session["session_uuid"],
        title=session.get("title", "New Chat"),
        actions=actions,
    )


@router.get("/sessions", response_model=list[SessionItem])
async def list_sessions(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    """List chat sessions for a user (most recent first)."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header:
        raise HTTPException(status_code=401, detail="Authorization header required")
    identity = await _resolve_identity(auth_header)
    user_id = identity["user_id"]

    rows = repo.list_sessions(user_id, limit=limit, offset=offset)
    return [
        SessionItem(
            session_id=r["session_uuid"],
            title=r["title"],
            created_at=str(r.get("created_at", "")),
            updated_at=str(r.get("updated_at", "")),
        )
        for r in rows
    ]


@router.get("/sessions/{session_uuid}", response_model=SessionMessages)
async def get_session_detail(session_uuid: str, request: Request):
    """Get the display messages for an existing session."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header:
        raise HTTPException(status_code=401, detail="Authorization header required")
    identity = await _resolve_identity(auth_header)
    user_id = identity["user_id"]

    session = repo.get_session(session_uuid)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.get("user_id") != user_id:
        raise HTTPException(status_code=403, detail="Not your session")

    display = repo.get_display_messages(session["id"])
    return SessionMessages(
        session_id=session["session_uuid"],
        title=session.get("title", ""),
        messages=display,
    )


@router.delete("/sessions/{session_uuid}")
async def delete_session(session_uuid: str, request: Request):
    """Delete a chat session and its messages."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header:
        raise HTTPException(status_code=401, detail="Authorization header required")
    identity = await _resolve_identity(auth_header)
    user_id = identity["user_id"]

    ok = repo.delete_session(session_uuid, user_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"ok": True}


@router.delete("/sessions")
async def delete_all_sessions(request: Request):
    """Delete all chat sessions for the authenticated user."""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header:
        raise HTTPException(status_code=401, detail="Authorization header required")
    identity = await _resolve_identity(auth_header)
    user_id = identity["user_id"]

    deleted = repo.delete_all_sessions(user_id)
    return {"ok": True, "deleted": deleted}
