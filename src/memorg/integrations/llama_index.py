"""Session-scoped long-term memory for LlamaIndex."""

import asyncio
from typing import Any, Optional

try:
    from llama_index.core.llms import ChatMessage, MessageRole
    from llama_index.core.memory.memory import BaseMemoryBlock
    from llama_index.core.utils import get_tokenizer
except ImportError as exc:
    raise ImportError('Install memorg with pip install "memorg[llama-index]"') from exc

from pydantic import ConfigDict, Field, PrivateAttr

from memorg.main import MemorgSystem


class _Results(str):
    """Keep multiline result boundaries without sharing state across queries."""

    def __new__(cls, parts: list[str]):
        value = super().__new__(cls, "\n".join(parts))
        value.parts = parts
        return value


class MemorgMemoryBlock(BaseMemoryBlock[str]):
    """Store complete flushed turns and retrieve them for the same session."""

    model_config = ConfigDict(arbitrary_types_allowed=True)
    system: MemorgSystem = Field(exclude=True)
    name: str = "memorg"
    max_results: int = Field(default=5, gt=0)
    retrieval_context_window: int = Field(default=3, gt=0)
    format_template: str = "{content}"
    _lock: asyncio.Lock = PrivateAttr(default_factory=asyncio.Lock)

    async def _session(self, key: str, create: bool = False) -> Optional[str]:
        storage = self.system.context_store.storage
        user_id = f"llama-index:{key}"
        sessions = await storage.query("sessions", {"user_id": user_id})
        for session in sessions:
            if session["system_config"].get("llama_index_session_id") == key:
                return session["id"]
        if create:
            session = await self.system.create_session(user_id, {"llama_index_session_id": key})
            return session.id
        return None

    async def _aput(self, messages: list[ChatMessage]) -> None:
        pending = {}
        topics = {}
        async with self._lock:
            for message in messages:
                key = message.additional_kwargs.get("session_id")
                if not key:
                    continue
                text = (message.content or "").strip()
                if message.role == MessageRole.USER:
                    pending[key] = text
                elif message.role == MessageRole.ASSISTANT:
                    user = pending.pop(key, None)
                    if not user or not text:
                        continue
                    if key not in topics:
                        session_id = await self._session(key, create=True)
                        conversation = await self.system.start_conversation(session_id)
                        topics[key] = await self.system.context_store.create_topic(
                            conversation.id, "LlamaIndex"
                        )
                    await self.system.add_exchange(topics[key].id, user, text)

    async def _aget(
        self, messages: Optional[list[ChatMessage]] = None, **block_kwargs: Any
    ) -> str:
        key = block_kwargs.get("session_id")
        if not messages or not key:
            return ""
        recent = messages[-self.retrieval_context_window:]
        query = "\n".join(m.content for m in recent if m.content).strip()
        if not query:
            return ""
        session_id = await self._session(key)
        if not session_id:
            return ""
        results = await self.system.search_context(
            query, session_ids=[session_id], max_results=self.max_results
        )
        parts = []
        for result in sorted(results, key=lambda r: r.score, reverse=True):
            exchange = result.entity
            content = (f"User: {exchange.user_message.raw_content}\n"
                       f"Assistant: {exchange.system_message.raw_content}")
            parts.append(self.format_template.format(content=content, score=result.score))
        return _Results(parts)

    async def atruncate(self, content: str, tokens_to_truncate: int) -> Optional[str]:
        parts = content.parts.copy() if isinstance(content, _Results) else content.splitlines()
        while parts and tokens_to_truncate > 0:
            removed = parts.pop()
            tokens_to_truncate -= len(get_tokenizer()(removed))
        return _Results(parts) if parts else None
