"""search_context scoping by session and user."""
import hashlib
import os
import tempfile
from unittest.mock import AsyncMock, Mock

import pytest

from memorg.main import MemorgSystem
from memorg.models import SearchScope
from memorg.storage.sqlite_storage import SQLiteStorageAdapter
from memorg.vector_store.usearch_vector_store import USearchVectorStore

DIM = 16


def _fake_embedding(text: str) -> list:
    digest = hashlib.sha256(text.encode()).digest()
    return [b / 255.0 for b in digest[:DIM]]


async def _embeddings_create(model, input):
    response = Mock()
    response.data = [Mock()]
    response.data[0].embedding = _fake_embedding(input)
    return response


@pytest.fixture
def system():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, "memorg.db")
        client = AsyncMock()
        client.embeddings.create = AsyncMock(side_effect=_embeddings_create)
        entity_response = Mock()
        entity_response.choices = [Mock()]
        entity_response.choices[0].message.content = "[]"
        client.chat.completions.create = AsyncMock(return_value=entity_response)
        yield MemorgSystem(
            storage=SQLiteStorageAdapter(db_path=db_path),
            vector_store=USearchVectorStore(db_path=db_path, vector_dim=DIM),
            openai_client=client,
            embedding_dim=DIM,
        )


async def _add(system, user_id, text):
    session = await system.create_session(user_id, {})
    conversation = await system.start_conversation(session.id)
    topic = await system.context_store.create_topic(conversation.id, "t")
    exchange = await system.add_exchange(topic.id, text, "noted")
    return session, exchange


def _ids(results):
    return {r.entity.get("id") for r in results}


@pytest.mark.asyncio
async def test_unscoped_search_still_sees_everything(system):
    _, alice_ex = await _add(system, "alice", "alice likes tea")
    _, bob_ex = await _add(system, "bob", "bob likes coffee")

    results = await system.search_context("likes", SearchScope.ALL, max_results=10)

    assert {alice_ex.id, bob_ex.id} <= _ids(results)


@pytest.mark.asyncio
async def test_session_ids_limits_results(system):
    alice_session, alice_ex = await _add(system, "alice", "alice likes tea")
    _, bob_ex = await _add(system, "bob", "bob likes coffee")

    results = await system.search_context(
        "likes", SearchScope.ALL, max_results=10, session_ids=[alice_session.id]
    )

    ids = _ids(results)
    assert alice_ex.id in ids
    assert bob_ex.id not in ids


@pytest.mark.asyncio
async def test_user_id_limits_results(system):
    _, alice_ex = await _add(system, "alice", "alice likes tea")
    _, bob_ex = await _add(system, "bob", "bob likes coffee")

    results = await system.search_context("likes", max_results=10, user_id="bob")

    ids = _ids(results)
    assert bob_ex.id in ids
    assert alice_ex.id not in ids


@pytest.mark.asyncio
async def test_session_and_user_must_both_match(system):
    alice_session, _ = await _add(system, "alice", "alice likes tea")
    await _add(system, "bob", "bob likes coffee")

    results = await system.search_context(
        "likes", max_results=10, session_ids=[alice_session.id], user_id="bob"
    )

    assert results == []


@pytest.mark.asyncio
async def test_unknown_scope_returns_nothing(system):
    await _add(system, "alice", "alice likes tea")

    assert await system.search_context("likes", session_ids=["missing"]) == []
    assert await system.search_context("likes", user_id="nobody") == []


@pytest.mark.asyncio
async def test_search_does_not_write_to_stdout(system, capsys):
    await _add(system, "alice", "alice likes tea")

    await system.search_context("likes", max_results=10)

    assert capsys.readouterr().out == ""
