import pytest
import asyncio
import os
import tempfile
from unittest.mock import Mock, AsyncMock
import numpy as np
from memorg.vector_store.vector_store import VectorStore
from memorg.vector_store.usearch_vector_store import USearchVectorStore

class TestVectorStore:
    """Test the VectorStore protocol."""
    
    def test_vector_store_protocol(self):
        """Test that VectorStore defines the correct interface."""
        # This is more of a compile-time check since VectorStore is a Protocol
        # We're just ensuring the methods exist
        assert hasattr(VectorStore, 'add_vector')
        assert hasattr(VectorStore, 'search_nearest')
        assert hasattr(VectorStore, 'delete_vector')
        assert hasattr(VectorStore, 'reindex')
        
        # Check that methods are coroutines (async)
        import inspect
        assert inspect.iscoroutinefunction(VectorStore.add_vector)
        assert inspect.iscoroutinefunction(VectorStore.search_nearest)
        assert inspect.iscoroutinefunction(VectorStore.delete_vector)
        assert inspect.iscoroutinefunction(VectorStore.reindex)

class TestUSearchVectorStore:
    """Test the USearchVectorStore implementation."""
    
    @pytest.mark.asyncio
    async def test_init_store(self):
        """Test that the vector store is initialized correctly."""
        with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as f:
            db_path = f.name
        index_path = db_path.replace('.db', '.usearch')
        
        try:
            store = USearchVectorStore(db_path=db_path, vector_dim=1536)
            # The database and index should be initialized automatically
            assert os.path.exists(db_path)
        finally:
            # Cleanup
            if os.path.exists(db_path):
                os.unlink(db_path)
            if os.path.exists(index_path):
                os.unlink(index_path)
    
    @pytest.mark.asyncio
    async def test_add_vectors_inserts_and_updates_in_one_batch(self, tmp_path, monkeypatch):
        path = str(tmp_path / "vectors.db")
        store = USearchVectorStore(path, vector_dim=3)
        await store.add_vector("old", [1, 0, 0], {"text_content": "before"})
        await store.add_vector("deleted", [0, 1, 0])
        await store.delete_vector("deleted")

        add = Mock(wraps=store.index.add)
        save = Mock(wraps=store._persist_index)
        monkeypatch.setattr(store.index, "add", add)
        monkeypatch.setattr(store, "_persist_index", save)
        await store.add_vectors([
            ("new", [0, 0, 1], None),
            ("old", [0, 0, 1], {"text_content": "after", "version": 2}),
            ("deleted", [1, 0, 0], {"text_content": "back"}),
            ("new", [0, 1, 0], None),
        ])
        add.assert_called_once()
        save.assert_called_once()
        assert len(store.index) == 3

        reopened = USearchVectorStore(path, vector_dim=3)
        assert (await reopened.get_stats())["metadata_count"] == 3
        for vector, expected, metadata in [
            ([0, 0, 1], "old", {"text_content": "after", "version": 2}),
            ([1, 0, 0], "deleted", {"text_content": "back"}),
            ([0, 1, 0], "new", {}),
        ]:
            [hit] = await reopened.search_nearest(vector, limit=1)
            assert hit["id"] == expected
            assert hit["metadata"] == metadata
            assert hit["text_content"] == metadata.get("text_content", "")

    @pytest.mark.asyncio
    async def test_empty_batch_does_no_work(self, tmp_path, monkeypatch):
        store = USearchVectorStore(str(tmp_path / "empty.db"), vector_dim=2)
        save = Mock()
        monkeypatch.setattr(store, "_persist_index", save)
        await store.add_vectors([])
        save.assert_not_called()
        assert len(store.index) == 0

    @pytest.mark.asyncio
    async def test_invalid_batch_keeps_previous_vectors(self, tmp_path):
        store = USearchVectorStore(str(tmp_path / "vectors.db"), vector_dim=2)
        await store.add_vector("old", [1, 0])
        with pytest.raises(ValueError):
            await store.add_vectors([("old", [0, 1], None), ("new", [1], None)])
        with pytest.raises(TypeError):
            await store.add_vectors([("new", [1, 0], None), ("old", [0, 1], {"bad": object()})])
        assert (await store.get_stats())["metadata_count"] == 1
        assert len(store.index) == 1
        [hit] = await store.search_nearest([1, 0], 1)
        assert hit["id"] == "old"

    @pytest.mark.asyncio
    async def test_partial_index_failure_restores_previous_vectors(self, tmp_path, monkeypatch):
        path = str(tmp_path / "rollback.db")
        store = USearchVectorStore(path, vector_dim=2)
        await store.add_vector("old", [1, 0], {"version": 1})
        add = store.index.add

        def fail_after_one(keys, vectors):
            add(keys[:1], vectors[:1])
            raise RuntimeError("partial insert")

        monkeypatch.setattr(store.index, "add", fail_after_one)
        with pytest.raises(RuntimeError, match="partial insert"):
            await store.add_vectors([
                ("new", [0, 1], None),
                ("old", [0, 1], {"version": 2}),
            ])

        for current in (store, USearchVectorStore(path, vector_dim=2)):
            assert len(current.index) == 1
            assert (await current.get_stats())["metadata_count"] == 1
            [hit] = await current.search_nearest([1, 0], limit=1)
            assert hit["id"] == "old"
            assert hit["metadata"] == {"version": 1}

    @pytest.mark.asyncio
    async def test_batch_spans_multiple_id_lookups(self, tmp_path):
        store = USearchVectorStore(str(tmp_path / "large.db"), vector_dim=3)
        vectors = np.random.default_rng(42).random((501, 3), dtype=np.float32)
        await store.add_vectors([(str(i), v.tolist(), None) for i, v in enumerate(vectors)])
        assert len(store.index) == len(vectors)
        assert (await store.get_stats())["metadata_count"] == len(vectors)
        for i in (0, 499, 500):
            np.testing.assert_allclose(store.index.get(i + 1), vectors[i])
