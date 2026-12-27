"""Tests for the LangChain chat history and retriever."""
import asyncio
from unittest.mock import Mock

import pytest

pytest.importorskip("langchain_core")

from langchain_core.documents import Document
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableLambda
from langchain_core.runnables.history import RunnableWithMessageHistory

from memorg.integrations.langchain import MemorgChatMessageHistory, MemorgRetriever
from memorg.main import MemorgSystem
from memorg.storage.sqlite_storage import SQLiteStorageAdapter
from memorg.vector_store.usearch_vector_store import USearchVectorStore


@pytest.fixture
def system(tmp_path, mock_openai_client):
    mock_openai_client.embeddings.create.return_value = Mock(data=[Mock(embedding=[0.1] * 8)])
    mock_openai_client.chat.completions.create.return_value = Mock(
        choices=[Mock(message=Mock(content="[]"))]
    )
    db_path = str(tmp_path / "memorg.db")
    return MemorgSystem(
        storage=SQLiteStorageAdapter(db_path),
        vector_store=USearchVectorStore(db_path, vector_dim=8),
        openai_client=mock_openai_client,
    )


@pytest.fixture
async def history(system):
    session = await system.create_session("user", {})
    return MemorgChatMessageHistory(system, session.id)


async def stored(system):
    """(user, assistant) text of every exchange row."""
    rows = await system.context_store.storage.query("exchanges", {})
    return [(r["user_message"]["raw_content"], r["system_message"]["raw_content"]) for r in rows]


def contents(messages):
    return [(message.type, message.content) for message in messages]


async def test_pair_is_one_exchange_and_reads_back(system, history):
    await history.aadd_messages([HumanMessage("hi"), AIMessage("hello")])

    assert await stored(system) == [("hi", "hello")]
    expected = [("human", "hi"), ("ai", "hello")]
    assert contents(await history.aget_messages()) == expected
    fresh = MemorgChatMessageHistory(system, history.session_id)
    assert contents(await fresh.aget_messages()) == expected


async def test_fresh_history_appends_in_order(system, history):
    await history.aadd_messages([HumanMessage("one"), AIMessage("1")])
    fresh = MemorgChatMessageHistory(system, history.session_id)
    await fresh.aadd_messages([HumanMessage("two"), AIMessage("2")])

    texts = [message.content for message in await history.aget_messages()]
    assert texts == ["one", "1", "two", "2"]
    assert len(await system.context_store.storage.query("conversations", {})) == 1


async def test_messages_are_in_time_order_across_topics(system, history):
    conversation = await system.start_conversation(history.session_id)
    topic_a = await system.context_store.create_topic(conversation.id, "A")
    topic_b = await system.context_store.create_topic(conversation.id, "B")
    for topic, text in [(topic_a, "one"), (topic_b, "two"), (topic_a, "three")]:
        await system.add_exchange(topic.id, text, "ok")
        await asyncio.sleep(0.02)  # the Windows clock can tick only every 16 ms

    messages = await history.aget_messages()
    assert [m.content for m in messages if m.type == "human"] == ["one", "two", "three"]


async def test_runnable_with_message_history(system, history):
    model_inputs = []

    def record(messages):
        model_inputs.append(contents(messages))
        return messages

    model = GenericFakeChatModel(messages=iter([AIMessage("hello"), AIMessage("tea")]))
    chain = RunnableWithMessageHistory(
        RunnableLambda(record) | model,
        lambda session_id: MemorgChatMessageHistory(system, session_id),
    )
    config = {"configurable": {"session_id": history.session_id}}

    await chain.ainvoke([HumanMessage("I like tea")], config)
    assert await stored(system) == [("I like tea", "hello")]
    await chain.ainvoke([HumanMessage("What do I like?")], config)
    assert await stored(system) == [("I like tea", "hello"), ("What do I like?", "tea")]

    first_turn = [("human", "I like tea"), ("ai", "hello")]
    assert model_inputs[1] == first_turn + [("human", "What do I like?")]


async def test_several_human_messages_then_reply_is_one_exchange(system, history):
    await history.aadd_messages([HumanMessage("a"), HumanMessage("b"), AIMessage("reply")])
    assert await stored(system) == [("a\nb", "reply")]


async def test_human_and_reply_in_separate_calls(system, history):
    await history.aadd_messages([HumanMessage("hi")])
    assert await stored(system) == []
    assert contents(await history.aget_messages()) == [("human", "hi")]

    await history.aadd_messages([AIMessage("hello")])
    assert await stored(system) == [("hi", "hello")]
    assert contents(await history.aget_messages()) == [("human", "hi"), ("ai", "hello")]


async def test_clear_between_calls_leaves_no_pending_turn(system, history):
    await history.aadd_messages([HumanMessage("stale")])
    await history.aclear()
    assert await history.aget_messages() == []

    with pytest.raises(ValueError, match="no human message"):
        await history.aadd_messages([AIMessage("late reply")])
    assert await stored(system) == []

    await history.aadd_messages([HumanMessage("new"), AIMessage("reply")])
    assert await stored(system) == [("new", "reply")]


async def test_clear_empties_only_this_session(system, history):
    other = MemorgChatMessageHistory(system, (await system.create_session("user", {})).id)
    await other.aadd_messages([HumanMessage("keep"), AIMessage("kept")])
    await history.aadd_messages([HumanMessage("hi"), AIMessage("hello")])

    await history.aclear()

    assert await history.aget_messages() == []
    assert await stored(system) == [("keep", "kept")]
    await history.aadd_messages([HumanMessage("again"), AIMessage("ok")])
    assert contents(await history.aget_messages()) == [("human", "again"), ("ai", "ok")]


async def test_tool_steps_do_not_split_the_exchange(system, history):
    call = {"name": "add", "args": {}, "id": "1"}
    await history.aadd_messages([
        SystemMessage("be nice"),
        HumanMessage("1+1?"),
        AIMessage("Let me check", tool_calls=[call]),
        ToolMessage("2", tool_call_id="1"),
        AIMessage("It is 2"),
    ])
    assert await stored(system) == [("1+1?", "It is 2")]


async def test_failed_add_can_be_retried(system, history, mock_openai_client):
    turn = [HumanMessage("hi"), AIMessage("hello")]
    mock_openai_client.embeddings.create.side_effect = RuntimeError("offline")
    with pytest.raises(RuntimeError):
        await history.aadd_messages(turn)
    mock_openai_client.embeddings.create.side_effect = None

    await history.aadd_messages(turn)
    assert await stored(system) == [("hi", "hello")]


async def test_failed_batch_stores_nothing_and_can_be_retried(system, history, mock_openai_client):
    await history.aadd_messages([HumanMessage("zero"), AIMessage("0")])
    batch = [HumanMessage("one"), AIMessage("1"), HumanMessage("two"), AIMessage("2")]
    embed = mock_openai_client.embeddings.create
    embed.side_effect = [embed.return_value, RuntimeError("offline")]
    with pytest.raises(RuntimeError):
        await history.aadd_messages(batch)
    assert await stored(system) == [("zero", "0")]
    embed.side_effect = None

    await history.aadd_messages(batch)
    texts = [message.content for message in await history.aget_messages()]
    assert texts == ["zero", "0", "one", "1", "two", "2"]
    assert (await system.context_store.vector_store.get_stats())["vector_count"] == 3


async def test_unknown_session_raises(system):
    history = MemorgChatMessageHistory(system, "missing")
    with pytest.raises(ValueError, match="session not found"):
        await history.aget_messages()
    with pytest.raises(ValueError, match="session not found"):
        await history.aadd_messages([HumanMessage("hi")])
    with pytest.raises(ValueError, match="session not found"):
        await history.aclear()


async def test_sync_methods_point_to_async(system, history):
    with pytest.raises(NotImplementedError, match="aget_messages"):
        history.messages
    with pytest.raises(NotImplementedError, match="aadd_messages"):
        history.add_messages([HumanMessage("hi")])
    with pytest.raises(NotImplementedError, match="aadd_messages"):
        history.add_user_message("hi")
    with pytest.raises(NotImplementedError, match="aclear"):
        history.clear()
    with pytest.raises(NotImplementedError, match="ainvoke"):
        MemorgRetriever(system=system).invoke("hi")


async def test_retriever_returns_documents(system, history):
    await history.aadd_messages([HumanMessage("I like tea"), AIMessage("Noted")])
    await history.aadd_messages([HumanMessage("I like jazz"), AIMessage("Nice")])

    # "tea" also hits the full-text index, which must not add duplicates.
    documents = await MemorgRetriever(system=system).ainvoke("tea")
    assert all(isinstance(document, Document) for document in documents)
    assert sorted(document.page_content for document in documents) == [
        "User: I like jazz\nSystem: Nice",
        "User: I like tea\nSystem: Noted",
    ]
    assert len(await MemorgRetriever(system=system, k=1).ainvoke("tea")) == 1


async def test_retriever_scoped_to_a_session(system, history):
    await history.aadd_messages([HumanMessage("I like tea"), AIMessage("Noted")])
    # More than search_context's 10 results, so filtering those would not be enough.
    other = MemorgChatMessageHistory(system, (await system.create_session("other", {})).id)
    for i in range(11):
        await other.aadd_messages([HumanMessage(f"secret tea {i}"), AIMessage("ok")])

    documents = await MemorgRetriever(system=system, session_id=history.session_id).ainvoke("tea")
    assert [document.page_content for document in documents] == ["User: I like tea\nSystem: Noted"]
    with pytest.raises(ValueError, match="session not found"):
        await MemorgRetriever(system=system, session_id="missing").ainvoke("tea")
