from __future__ import annotations

import logging

from core.memory.conversation import ConversationMemory
from core.memory.long_term import LongTermMemory
from core.module import Module

logger = logging.getLogger(__name__)


class MemoryModule(Module):
    def init(self) -> None:
        ai_complete = self._get_ai_complete()
        self._conversation = ConversationMemory(ai_complete=ai_complete)
        self._long_term = LongTermMemory(ai_complete=ai_complete)
        self.container.register("conversation_memory", self._conversation)
        self.container.register("long_term_memory", self._long_term)
        logger.info("Memory module initialized")

    def _get_ai_complete(self):
        try:
            gw = self.container.resolve("aigatewaymodule")
            return gw.complete
        except Exception:
            return None
