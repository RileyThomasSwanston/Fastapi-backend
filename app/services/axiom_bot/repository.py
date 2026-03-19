"""Data access for Axiom Bot chat sessions and display messages."""
from __future__ import annotations

import json
import uuid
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


class AxiomBotRepository:
    """CRUD for agent_chat_sessions + agent_chat_messages."""

    def __init__(self):
        self.engine = engine
        backend = (engine.url.get_backend_name() or "").lower()
        self.is_sqlite = backend.startswith("sqlite")
        self.now_sql = "CURRENT_TIMESTAMP" if self.is_sqlite else "NOW()"

    def _json_expr(self, name: str) -> str:
        return f":{name}" if self.is_sqlite else f"CAST(:{name} AS JSONB)"

    def _dump(self, value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, default=str)

    def _hydrate_session(self, row: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(row)
        data["messages"] = _load_json(data.get("messages"), [])
        data["context_json"] = _load_json(data.get("context_json"), {})
        return data

    # ── Session queries ───────────────────────────────────────────────

    def get_session(self, session_uuid: str) -> Optional[Dict[str, Any]]:
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    text("SELECT * FROM agent_chat_sessions WHERE session_uuid = :uuid"),
                    {"uuid": session_uuid},
                )
                .mappings()
                .first()
            )
        return self._hydrate_session(row) if row else None

    def list_sessions(
        self, user_id: str, *, limit: int = 50, offset: int = 0
    ) -> List[Dict[str, Any]]:
        with self.engine.begin() as conn:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT id, session_uuid, user_id, clinician_id,
                               user_type, title, created_at, updated_at
                        FROM agent_chat_sessions
                        WHERE user_id = :uid
                        ORDER BY updated_at DESC
                        LIMIT :lim OFFSET :off
                        """
                    ),
                    {"uid": user_id, "lim": limit, "off": offset},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def create_session(
        self,
        *,
        user_id: str,
        clinician_id: Optional[int] = None,
        user_type: str = "clinician",
        title: str = "New Chat",
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        session_uuid = str(uuid.uuid4())
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        f"""
                        INSERT INTO agent_chat_sessions (
                            session_uuid, user_id, clinician_id, user_type,
                            title, messages, context_json
                        )
                        VALUES (
                            :uuid, :uid, :cid, :utype,
                            :title,
                            {self._json_expr("messages")},
                            {self._json_expr("ctx")}
                        )
                        RETURNING *
                        """
                    ),
                    {
                        "uuid": session_uuid,
                        "uid": user_id,
                        "cid": clinician_id,
                        "utype": user_type,
                        "title": title,
                        "messages": self._dump([]),
                        "ctx": self._dump(context or {}),
                    },
                )
                .mappings()
                .first()
            )
        return self._hydrate_session(row)

    def update_session(
        self,
        session_uuid: str,
        *,
        messages: Optional[List[Dict[str, Any]]] = None,
        title: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        sets: List[str] = [f"updated_at = {self.now_sql}"]
        params: Dict[str, Any] = {"uuid": session_uuid}

        if messages is not None:
            sets.append(f"messages = {self._json_expr('messages')}")
            params["messages"] = self._dump(messages)
        if title is not None:
            sets.append("title = :title")
            params["title"] = title
        if context is not None:
            sets.append(f"context_json = {self._json_expr('ctx')}")
            params["ctx"] = self._dump(context)

        stmt = f"""
            UPDATE agent_chat_sessions
            SET {', '.join(sets)}
            WHERE session_uuid = :uuid
            RETURNING *
        """
        with self.engine.begin() as conn:
            row = conn.execute(text(stmt), params).mappings().first()
        return self._hydrate_session(row) if row else None

    def delete_session(self, session_uuid: str, user_id: str) -> bool:
        with self.engine.begin() as conn:
            result = conn.execute(
                text(
                    "DELETE FROM agent_chat_sessions "
                    "WHERE session_uuid = :uuid AND user_id = :uid"
                ),
                {"uuid": session_uuid, "uid": user_id},
            )
        return result.rowcount > 0

    def delete_all_sessions(self, user_id: str) -> int:
        with self.engine.begin() as conn:
            result = conn.execute(
                text("DELETE FROM agent_chat_sessions WHERE user_id = :uid"),
                {"uid": user_id},
            )
        return int(result.rowcount or 0)

    # ── Display messages (user / bot text only) ───────────────────────

    def get_display_messages(self, session_id: int) -> List[Dict[str, Any]]:
        with self.engine.begin() as conn:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT id, sender, content, created_at
                        FROM agent_chat_messages
                        WHERE session_id = :sid
                        ORDER BY created_at ASC
                        """
                    ),
                    {"sid": session_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def add_display_message(
        self, session_id: int, sender: str, content: str
    ) -> Dict[str, Any]:
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO agent_chat_messages (session_id, sender, content)
                        VALUES (:sid, :sender, :content)
                        RETURNING *
                        """
                    ),
                    {"sid": session_id, "sender": sender, "content": content},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else {}
