"""LangChain adapters: chat message history and retriever backed by memorg.

Needs the ``langchain`` extra: ``pip install "memorg[langchain]"``. memorg is
async-only, so use LangChain's async methods (``ainvoke``, ``aget_messages``,
``aadd_messages``, ``aclear``).
"""

from typing import Any, Dict, List, Optional, Sequence

from langchain_core.chat_history import BaseChatMessageHistory
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.retrievers import BaseRetriever

from memorg.main import MemorgSystem


async def _conversation_ids(system: MemorgSystem, session_id: str) -> List[str]:
    session = await system.context_store.storage.read("sessions", session_id)
    if session is None:
        raise ValueError("session not found")
    return [conversation["id"] for conversation in session["conversations"]]


async def _session_exchanges(system: MemorgSystem, session_id: str) -> List[Dict[str, Any]]:
    """Stored exchange rows of a session, oldest first."""
    # Read each row by id: the copies nested in parent rows are not kept up to date.
    storage = system.context_store.storage
    exchanges: List[Dict[str, Any]] = []
    for conversation_id in await _conversation_ids(system, session_id):
        conversation = await storage.read("conversations", conversation_id) or {}
        for topic_ref in conversation.get("topics", []):
            topic = await storage.read("topics", topic_ref["id"]) or {}
            exchanges.extend(topic.get("exchanges", []))
    # Topics can alternate, so order by time (UTC ISO strings), not by topic.
    return sorted(exchanges, key=lambda exchange: exchange["created_at"])


class MemorgChatMessageHistory(BaseChatMessageHistory):
    """Chat history of one memorg session.

    memorg stores user/assistant pairs, so human messages wait in memory until
    an AI reply completes the exchange; several waiting messages are joined
    with newlines. Waiting messages are visible to ``aget_messages`` on this
    object only and are lost if it is discarded before the reply.

    Only text is stored. System messages, tool messages, and AI messages that
    are tool calls or have no text are skipped.
    """

    def __init__(self, system: MemorgSystem, session_id: str):
        self.system = system
        self.session_id = session_id
        self._pending: List[str] = []

    async def aget_messages(self) -> List[BaseMessage]:
        messages: List[BaseMessage] = []
        for exchange in await _session_exchanges(self.system, self.session_id):
            messages.append(HumanMessage(exchange["user_message"]["raw_content"]))
            messages.append(AIMessage(exchange["system_message"]["raw_content"]))
        messages.extend(HumanMessage(text) for text in self._pending)
        return messages

    async def aadd_messages(self, messages: Sequence[BaseMessage]) -> None:
        """Add messages, storing one exchange per AI reply.

        If a call fails, the exchanges it completed are erased, so it can be
        retried as a whole. One case is not covered: if ``add_exchange`` fails
        after saving its row (a vector store write error), that row stays.
        Raises ``ValueError`` for an AI reply with no human text before it.
        """
        # Fail before queueing if the session is unknown.
        await _conversation_ids(self.system, self.session_id)
        pending = list(self._pending)
        stored: List[str] = []
        try:
            for message in messages:
                text = message.text
                if not text.strip():
                    continue
                if isinstance(message, HumanMessage):
                    pending.append(text)
                elif isinstance(message, AIMessage) and not message.tool_calls:
                    if not pending:
                        raise ValueError("AI message has no human message to pair with")
                    exchange = await self.system.add_exchange(
                        await self._topic_id(), "\n".join(pending), text
                    )
                    stored.append(exchange.id)
                    pending = []
        except BaseException:  # also when the task is cancelled
            if stored:
                await self.system.retention.forget(stored, vacuum=False)
            raise
        self._pending = pending

    async def aclear(self) -> None:
        """Erase the session's conversations and drop waiting human messages."""
        self._pending = []
        for conversation_id in await _conversation_ids(self.system, self.session_id):
            await self.system.forget_conversation(conversation_id)

    @property
    def messages(self) -> List[BaseMessage]:  # type: ignore[override]
        raise NotImplementedError("memorg is async-only: use `await history.aget_messages()`")

    def add_messages(self, messages: Sequence[BaseMessage]) -> None:
        raise NotImplementedError("memorg is async-only: use `await history.aadd_messages(...)`")

    def clear(self) -> None:
        raise NotImplementedError("memorg is async-only: use `await history.aclear()`")

    async def _topic_id(self) -> str:
        """The session's latest topic, created if there is none."""
        store = self.system.context_store
        conversation_ids = await _conversation_ids(self.system, self.session_id)
        if conversation_ids:
            conversation_id = conversation_ids[-1]
        else:
            conversation_id = (await self.system.start_conversation(self.session_id)).id
        conversation = await store.storage.read("conversations", conversation_id)
        if conversation and conversation["topics"]:
            return conversation["topics"][-1]["id"]
        return (await store.create_topic(conversation_id, "Chat history")).id


class MemorgRetriever(BaseRetriever):
    """Retriever over memorg's search.

    By default it uses ``MemorgSystem.search_context``, which searches the
    whole database across sessions and users. Set ``session_id`` to search
    only the exchanges of that session.
    """

    system: MemorgSystem
    session_id: Optional[str] = None
    k: int = 10
    """Most documents to return. ``search_context`` itself returns at most 10."""

    async def _aget_relevant_documents(self, query: str, *, run_manager: Any) -> List[Document]:
        if self.session_id is None:
            results = await self.system.search_context(query, max_results=self.k)
        else:
            # search_context has no session filter, and filtering its top 10 would
            # drop matches when other sessions rank higher, so rank this session's rows.
            exchanges = await _session_exchanges(self.system, self.session_id)
            retrieval = self.system.retrieval_system
            processed = await retrieval.process_query(query, {})
            ranked = await retrieval.rank_results(exchanges, processed, {}, items_per_page=self.k)
            results = ranked["results"]

        documents = {}
        for result in results:
            item = result.entity
            if "user_message" in item:  # a stored exchange row
                text = (
                    f"User: {item['user_message']['raw_content']}\n"
                    f"System: {item['system_message']['raw_content']}"
                )
            else:
                text = item.get("content")
            # Session, conversation and topic rows have no text of their own.
            if text and item["id"] not in documents:
                documents[item["id"]] = Document(
                    id=item["id"],
                    page_content=text,
                    metadata={**(item.get("metadata") or {}), "score": result.score},
                )
        return list(documents.values())[: self.k]

    def _get_relevant_documents(self, query: str, *, run_manager: Any) -> List[Document]:
        raise NotImplementedError("memorg is async-only: use `await retriever.ainvoke(query)`")
