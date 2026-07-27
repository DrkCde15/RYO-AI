from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from core.database.repository import BaseRepository

logger = logging.getLogger(__name__)


@dataclass
class ConversationEntry:
    role: str
    content: str
    timestamp: str = field(default_factory=lambda: datetime.utcnow().isoformat())


MAX_HISTORY = 50
SUMMARIZE_AFTER = 30


class ConversationMemory:
    def __init__(self, ai_complete=None) -> None:
        self._repo = BaseRepository()
        self._ai_complete = ai_complete

    def add_message(self, session_id: str, message: str, role: str) -> None:
        import uuid
        self._repo.insert("message_store", {
            "id": str(uuid.uuid4()),
            "session_id": session_id,
            "message": message,
            "type": role,
        })
        self._maybe_prune(session_id)

    def get_history(self, session_id: str, limit: int = MAX_HISTORY) -> list[ConversationEntry]:
        rows = self._repo.find_all(
            "message_store", "session_id = ?", (session_id,),
            order="timestamp ASC", limit=limit,
        )
        return [ConversationEntry(role=r["type"], content=r["message"], timestamp=r["timestamp"]) for r in rows]

    def get_history_for_prompt(self, session_id: str, limit: int = 10) -> str:
        entries = self.get_history(session_id, limit)
        if not entries:
            return ""
        lines = [f"{e.role}: {e.content}" for e in entries]
        return "\n".join(lines)

    def _count_messages(self, session_id: str) -> int:
        result = self._repo.raw_query(
            "SELECT COUNT(*) as cnt FROM message_store WHERE session_id = ?",
            (session_id,), fetchone=True,
        )
        return result["cnt"] if result else 0

    def _maybe_prune(self, session_id: str) -> None:
        count = self._count_messages(session_id)
        if count <= SUMMARIZE_AFTER:
            return

        old_entries = self._repo.find_all(
            "message_store", "session_id = ?", (session_id,),
            order="timestamp ASC", limit=count - SUMMARIZE_AFTER // 2,
        )
        if not old_entries or not self._ai_complete:
            return

        old_text = "\n".join(f"{e['type']}: {e['message']}" for e in old_entries)

        try:
            summary = self._ai_complete(
                f"Resuma esta conversa em 2-3 frases, mantendo fatos importantes:\n\n{old_text}",
                system_prompt="Voce e um sumarizador de conversas. Seja conciso.",
                temperature=0.0,
            )
        except Exception as e:
            logger.warning("Failed to summarize conversation: %s", e)
            return

        oldest_id = old_entries[0]["id"]
        self._repo.delete("message_store",
                          "session_id = ? AND timestamp <= (SELECT timestamp FROM message_store WHERE id = ?)",
                          (session_id, oldest_id))

        self._repo.insert("message_store", {
            "id": str(__import__("uuid").uuid4()),
            "session_id": session_id,
            "message": f"[Resumo anterior]: {summary}",
            "type": "system",
        })

        logger.info("Pruned conversation %s: kept %d + summary", session_id, SUMMARIZE_AFTER // 2)

    def clear(self, session_id: str) -> None:
        self._repo.delete("message_store", "session_id = ?", (session_id,))
