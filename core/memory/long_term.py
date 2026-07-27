from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime
from typing import Any

from core.database.repository import BaseRepository

logger = logging.getLogger(__name__)


class LongTermMemory:
    def __init__(self, ai_complete=None) -> None:
        self._repo = BaseRepository()
        self._ai_complete = ai_complete

    def store_fact(self, username: str, fact: str, source: str = "",
                   tags: list[str] | None = None) -> bool:
        return self._repo.insert("agent_tasks", {
            "id": str(uuid.uuid4()),
            "username": username,
            "objective": f"[FATO] {fact}",
            "status": "memoria",
            "result": json.dumps({"source": source, "tags": tags or [], "timestamp": datetime.utcnow().isoformat()}),
        })

    def get_facts(self, username: str, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._repo.find_all(
            "agent_tasks", "username = ? AND status = 'memoria'", (username,),
            order="created_at DESC", limit=limit,
        )
        result = []
        for r in rows:
            try:
                extra = json.loads(r.get("result", "{}"))
            except (json.JSONDecodeError, TypeError):
                extra = {}
            result.append({
                "id": r["id"],
                "fact": r["objective"].replace("[FATO] ", "", 1) if r["objective"].startswith("[FATO] ") else r["objective"],
                "source": extra.get("source", ""),
                "tags": extra.get("tags", []),
                "created_at": r["created_at"],
            })
        return result

    def extract_and_store(self, username: str, text: str) -> list[str]:
        if not self._ai_complete:
            return []

        try:
            response = self._ai_complete(
                f"Extraia fatos importantes desta conversa. "
                f"Retorne apenas JSON: uma lista de strings.\n\n{text}",
                system_prompt="Extraia fatos objetivos e importantes. Ignore saudações.",
                temperature=0.0,
            )
        except Exception as e:
            logger.debug("Fact extraction failed: %s", e)
            return []

        facts = self._parse_facts(response)
        stored = []
        for fact in facts:
            if len(fact) > 20:
                self.store_fact(username, fact, source="conversa")
                stored.append(fact)
        return stored

    @staticmethod
    def _parse_facts(response: str) -> list[str]:
        try:
            data = json.loads(response)
            if isinstance(data, list):
                return [str(item) for item in data]
            return []
        except (json.JSONDecodeError, TypeError):
            match = re.findall(r'"([^"]+)"', response)
            return [m for m in match if len(m) > 10] if match else []
