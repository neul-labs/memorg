"""Tests for memorg.memory.store.HierarchicalMemoryStore against a temporary SQLite file."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from memorg.memory.core import MemoryItem, MemoryQuery, MemoryScope, MemoryType
from memorg.memory.store import HierarchicalMemoryStore
from memorg.storage.sqlite_storage import SQLiteStorageAdapter
from memorg.vector_store.usearch_vector_store import USearchVectorStore

_NOW = datetime(2026, 1, 2, 3, 4, 5)


@pytest.fixture
def store(tmp_path):
    storage = SQLiteStorageAdapter(str(tmp_path / "memorg.db"))
    return HierarchicalMemoryStore(storage, AsyncMock(), openai_client=None)


def _item(item_id, item_type, content="", parent_id=None, **kwargs):
    return MemoryItem(
        id=item_id,
        type=item_type,
        content=content,
        metadata=kwargs.pop("metadata", {}),
        created_at=_NOW,
        updated_at=_NOW,
        parent_id=parent_id,
        **kwargs,
    )


@pytest.mark.parametrize("item_type", list(MemoryType))
async def test_store_retrieve_round_trip(store, item_type):
    item = _item(
        "item-1", item_type, "some content", parent_id="parent-1",
        metadata={"title": "A title"}, tags=["a", "b"], importance_score=0.25,
    )
    assert await store.store(item) == "item-1"

    loaded = await store.retrieve("item-1")
    assert loaded.id == "item-1"
    assert loaded.type == item_type
    assert loaded.content == "some content"
    assert loaded.parent_id == "parent-1"
    assert loaded.tags == ["a", "b"]
    assert loaded.importance_score == 0.25
    assert loaded.metadata["title"] == "A title"
    assert loaded.created_at == _NOW


async def test_retrieve_missing_returns_none(store):
    assert await store.retrieve("missing") is None


async def test_exchange_with_embedding_is_added_to_vector_store(store):
    await store.store(_item("ex-1", MemoryType.EXCHANGE, "hi", parent_id="t-1", embedding=[0.1, 0.2]))
    store.vector_store.add_vector.assert_awaited_once_with(
        "ex-1", [0.1, 0.2],
        metadata={"text_content": "hi", "type": "exchange", "parent_id": "t-1"},
    )


@pytest.mark.parametrize("item_type", [MemoryType.DOCUMENT, MemoryType.ENTITY, MemoryType.CUSTOM])
async def test_custom_memory_is_indexed_for_semantic_search(tmp_path, mock_openai_client, item_type):
    db_path = str(tmp_path / "memorg.db")
    vector_store = USearchVectorStore(db_path, vector_dim=2)
    embedding = [0.1, 0.2]
    mock_openai_client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(embedding=embedding)]
    )
    store = HierarchicalMemoryStore(
        SQLiteStorageAdapter(db_path), vector_store, mock_openai_client
    )
    item = _item(
        "memory-1", item_type, "quarterly budget review",
        parent_id="parent-1", embedding=embedding,
    )
    await store.store(item)

    hits = await vector_store.search_nearest(embedding, 10)
    assert [hit["id"] for hit in hits] == [item.id]
    assert hits[0]["metadata"] == {
        "text_content": item.content, "type": item_type.value, "parent_id": item.parent_id,
    }

    # No shared keywords: this record must come from the vector index.
    results = await store.search(MemoryQuery(text="financial planning", scope=MemoryScope.GLOBAL))
    assert [(result.item.id, result.match_type) for result in results] == [(item.id, "semantic")]
    assert results[0].item.type == item_type


@pytest.mark.parametrize("embedding", [None, []])
async def test_custom_memory_without_embedding_is_still_keyword_searchable(store, embedding):
    await store.store(_item("doc-1", MemoryType.DOCUMENT, "budget review", embedding=embedding))
    store.vector_store.add_vector.assert_not_awaited()

    results = await store.search(MemoryQuery(text="budget", scope=MemoryScope.GLOBAL))
    assert [(result.item.id, result.match_type) for result in results] == [("doc-1", "keyword")]


async def test_update(store):
    await store.store(_item("t-1", MemoryType.TOPIC, "content", metadata={"title": "Old"}))

    assert await store.update("t-1", {"importance_score": 0.9, "tags": ["x"], "colour": "red"})

    loaded = await store.retrieve("t-1")
    assert loaded.importance_score == 0.9
    assert loaded.tags == ["x"]
    assert loaded.metadata == {"title": "Old", "colour": "red"}
    assert loaded.updated_at > _NOW


async def test_update_missing_returns_false(store):
    assert await store.update("missing", {"importance_score": 1.0}) is False


async def test_delete(store):
    await store.store(_item("d-1", MemoryType.DOCUMENT, "doc"))
    await store.store(_item("t-1", MemoryType.TOPIC, "topic"))

    assert await store.delete("t-1") is True
    assert await store.retrieve("t-1") is None
    assert await store.retrieve("d-1") is not None
    assert await store.delete("t-1") is False
    assert await store.delete("missing") is False


async def test_parent_and_children(store):
    await store.store(_item("conv-1", MemoryType.CONVERSATION, "conversation"))
    await store.store(_item("topic-1", MemoryType.TOPIC, "first", parent_id="conv-1"))
    await store.store(_item("topic-2", MemoryType.TOPIC, "second", parent_id="conv-1"))
    await store.store(_item("note-1", MemoryType.CUSTOM, "note", parent_id="conv-1"))
    await store.store(_item("ex-1", MemoryType.EXCHANGE, "exchange", parent_id="topic-1"))

    children = await store.get_children("conv-1")
    assert sorted(child.id for child in children) == ["note-1", "topic-1", "topic-2"]

    topics = await store.get_children("conv-1", MemoryType.TOPIC)
    assert sorted(child.id for child in topics) == ["topic-1", "topic-2"]

    assert await store.get_children("ex-1") == []

    parent = await store.get_parent("ex-1")
    assert parent.id == "topic-1"
    assert (await store.get_parent(parent.id)).id == "conv-1"
    assert await store.get_parent("conv-1") is None


async def test_keyword_search_finds_content(store):
    await store.store(_item("t-1", MemoryType.TOPIC, "quarterly budget review"))
    await store.store(_item("t-2", MemoryType.TOPIC, "holiday plans"))

    results = await store.search(MemoryQuery(text="budget", scope=MemoryScope.GLOBAL))

    assert [(r.item.id, r.match_type) for r in results] == [("t-1", "keyword")]


def _enable_semantic_search(store, vector_results):
    client = AsyncMock()
    client.embeddings.create = AsyncMock(
        return_value=SimpleNamespace(data=[SimpleNamespace(embedding=[0.1, 0.2])])
    )
    store.openai_client = client
    store.vector_store.search_nearest = AsyncMock(return_value=vector_results)


async def test_semantic_hits_are_filtered(store):
    await store.store(_item("t-keep", MemoryType.TOPIC, "budget review", metadata={"source": "keep"}))
    await store.store(_item("t-drop", MemoryType.TOPIC, "budget review", metadata={"source": "drop"}))
    _enable_semantic_search(store, [
        {"id": "t-keep", "score": 0.9},
        {"id": "t-drop", "score": 0.8},
    ])

    results = await store.search(MemoryQuery(
        text="budget", scope=MemoryScope.GLOBAL, filters={"source": "keep"},
    ))

    assert [r.item.id for r in results] == ["t-keep"]


async def test_item_matched_semantically_and_by_keyword_appears_once(store):
    await store.store(_item("t-1", MemoryType.TOPIC, "quarterly budget review"))
    _enable_semantic_search(store, [{"id": "t-1", "score": 0.9}])

    results = await store.search(MemoryQuery(text="budget", scope=MemoryScope.GLOBAL))

    assert [(r.item.id, r.match_type, r.score) for r in results] == [("t-1", "semantic", 0.9)]


async def test_semantic_search_ranks_nearest_first(tmp_path, mock_openai_client):
    db_path = str(tmp_path / "memorg.db")
    mock_openai_client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(embedding=[1.0, 0.0])]
    )
    store = HierarchicalMemoryStore(
        SQLiteStorageAdapter(db_path), USearchVectorStore(db_path, vector_dim=2),
        mock_openai_client,
    )
    await store.store(_item("far", MemoryType.DOCUMENT, "gardening", embedding=[0.0, 1.0]))
    await store.store(_item("near", MemoryType.DOCUMENT, "budget", embedding=[1.0, 0.0]))

    results = await store.search(MemoryQuery(text="finance", scope=MemoryScope.GLOBAL))

    assert [result.item.id for result in results] == ["near", "far"]
