import json
import pytest
import asyncio
import os
import tempfile
import logging
import sqlite3
from unittest.mock import Mock, AsyncMock
from memorg.storage.sqlite_storage import SQLiteStorageAdapter
from memorg.models import Session, Conversation, Topic, Exchange, Entity, SearchResult, Message, ParsedContent
from datetime import datetime

class TestSQLiteStorage:
    """Test the SQLiteStorageAdapter implementation."""
    
    @pytest.fixture
    def temp_db_path(self):
        """Create a temporary database path for testing."""
        with tempfile.NamedTemporaryFile(suffix='.db', delete=False) as f:
            db_path = f.name
        yield db_path
        # Cleanup
        if os.path.exists(db_path):
            os.unlink(db_path)
    
    @pytest.fixture
    def storage_adapter(self, temp_db_path):
        """Create a SQLiteStorageAdapter instance for testing."""
        adapter = SQLiteStorageAdapter(db_path=temp_db_path)
        # Ensure the database is initialized
        adapter._init_db()
        return adapter
    
    @pytest.mark.asyncio
    async def test_init_db(self, temp_db_path):
        """Test that the database is initialized correctly."""
        adapter = SQLiteStorageAdapter(db_path=temp_db_path)
        # The database should be initialized automatically
        assert os.path.exists(temp_db_path)
    
    @pytest.mark.asyncio
    async def test_write_and_read(self, storage_adapter):
        """Test writing and reading data."""
        test_data = {
            "id": "test-1",
            "name": "Test Item",
            "value": 42
        }
        
        # Write data
        await storage_adapter.write("sessions", "test-1", test_data)
        
        # Read data
        result = await storage_adapter.read("sessions", "test-1")
        
        assert result == test_data
    
    @pytest.mark.asyncio
    async def test_update_existing_record(self, storage_adapter):
        """Test updating an existing record."""
        # Initial data
        initial_data = {"id": "test-1", "name": "Initial", "value": 1}
        await storage_adapter.write("sessions", "test-1", initial_data)
        
        # Updated data
        updated_data = {"id": "test-1", "name": "Updated", "value": 2}
        await storage_adapter.write("sessions", "test-1", updated_data)
        
        # Read data
        result = await storage_adapter.read("sessions", "test-1")
        
        assert result == updated_data
        assert result["name"] == "Updated"
        assert result["value"] == 2
    
    @pytest.mark.asyncio
    async def test_read_nonexistent_record(self, storage_adapter):
        """Test reading a nonexistent record returns None."""
        result = await storage_adapter.read("sessions", "nonexistent")
        assert result is None
    
    @pytest.mark.asyncio
    async def test_delete_record(self, storage_adapter):
        """Test deleting a record."""
        # Write data
        test_data = {"id": "test-1", "name": "Test Item", "value": 42}
        await storage_adapter.write("sessions", "test-1", test_data)
        
        # Delete data
        await storage_adapter.delete("sessions", "test-1")
        
        # Try to read deleted data
        result = await storage_adapter.read("sessions", "test-1")
        assert result is None
    
    @pytest.mark.asyncio
    async def test_query_with_filter(self, storage_adapter):
        """Test querying with a filter."""
        # Write test data
        data1 = {"id": "test-1", "name": "Item 1", "category": "A"}
        data2 = {"id": "test-2", "name": "Item 2", "category": "B"}
        data3 = {"id": "test-3", "name": "Item 3", "category": "A"}
        
        await storage_adapter.write("sessions", "test-1", data1)
        await storage_adapter.write("sessions", "test-2", data2)
        await storage_adapter.write("sessions", "test-3", data3)
        
        result = await storage_adapter.query("sessions", {"category": "A"})
        assert sorted(item["id"] for item in result) == ["test-1", "test-3"]

        assert await storage_adapter.query("sessions", {"category": "C"}) == []

    @pytest.mark.asyncio
    async def test_get_stats(self, storage_adapter):
        """Test getting storage statistics."""
        # Write some test data
        test_data = {"id": "test-1", "name": "Test Item", "value": 42}
        await storage_adapter.write("sessions", "test-1", test_data)
        
        # Get stats
        stats = await storage_adapter.get_stats()
        
        # Stats should be a dictionary with the expected keys
        assert isinstance(stats, dict)
        assert "active_items" in stats
        assert "compressed_items" in stats

    @pytest.mark.asyncio
    async def test_get_stats_failure_returns_fallback_and_logs(self, storage_adapter, temp_db_path, caplog):
        """A storage error returns the fallback stats instead of raising."""
        with sqlite3.connect(temp_db_path) as conn:
            conn.execute("DROP TABLE exchanges")

        with caplog.at_level(logging.ERROR, logger="memorg.storage.sqlite_storage"):
            stats = await storage_adapter.get_stats()

        assert stats == {"active_items": 0, "compressed_items": 0}
        assert "Error getting storage stats" in caplog.text

    @pytest.mark.asyncio
    async def test_text_search_indexes_message_fields_not_metadata(self, storage_adapter):
        adapter = storage_adapter
        exchange = {
            "user_message": {"raw_content": "a kangaroo"},
            "system_message": {"raw_content": "in Australia"},
            "importance_score": 0, "embedding": [0.429, 0.195],
        }
        await adapter.write("exchanges", "privateidentifier", exchange)

        async def search(term):
            return await adapter.query("exchanges", {"$text": {"$search": term}})

        assert await search("kangaroo") == [exchange]
        assert await search("Australia") == [exchange]
        for excluded in ("user_message", "importance_score", "0", "429", "privateidentifier"):
            assert await search(excluded) == []

        revised = {"system_message": {"raw_content": "wombat"}}
        await adapter.write("exchanges", "privateidentifier", revised)
        assert await search("kangaroo") == []
        assert await search("wombat") == [revised]
        await adapter.delete("exchanges", "privateidentifier")
        assert await search("wombat") == []


    @pytest.mark.asyncio
    @pytest.mark.parametrize("collection", ["sessions", "conversations", "topics", "exchanges", "custom_memory"])
    async def test_generic_memory_text_search(self, storage_adapter, collection):
        data = {"content": "platypus", "metadata": {"secretword": "ignored"}}
        await storage_adapter.write(collection, "example", data)
        assert await storage_adapter.query(collection, {"$text": {"$search": "platypus"}}) == [data]
        assert await storage_adapter.query(collection, {"$text": {"$search": "secretword"}}) == []


    @pytest.mark.asyncio
    @pytest.mark.parametrize("collection", ["conversations", "topics"])
    async def test_titles_and_summaries_are_searchable(self, storage_adapter, collection):
        data = {"title": "Woodlands", "summary": "Habitats", "embedding": [4287]}
        await storage_adapter.write(collection, "example", data)
        for term in ("Woodlands", "Habitats"):
            assert await storage_adapter.query(collection, {"$text": {"$search": term}}) == [data]
        assert await storage_adapter.query(collection, {"$text": {"$search": "4287"}}) == []


    @pytest.fixture
    def legacy_exchanges_db(self, temp_db_path):
        with sqlite3.connect(temp_db_path) as db:
            db.executescript("""
                CREATE TABLE exchanges (id TEXT PRIMARY KEY, data TEXT, created_at TIMESTAMP, updated_at TIMESTAMP);
                CREATE VIRTUAL TABLE exchanges_fts USING fts5(id, content, data);
                CREATE TRIGGER exchanges_ai AFTER INSERT ON exchanges BEGIN
                    INSERT INTO exchanges_fts VALUES (new.id, json_extract(new.data, '$.content'), new.data);
                END;
                CREATE TRIGGER exchanges_au AFTER UPDATE ON exchanges BEGIN
                    UPDATE exchanges_fts SET content=json_extract(new.data, '$.content'), data=new.data WHERE id=old.id;
                END;
                CREATE TRIGGER exchanges_ad AFTER DELETE ON exchanges BEGIN
                    DELETE FROM exchanges_fts WHERE id=old.id;
                END;
            """)
        return temp_db_path

    @pytest.mark.asyncio
    async def test_migrate_legacy_full_text_index_once(self, legacy_exchanges_db):
        temp_db_path = legacy_exchanges_db
        data = {"user_message": {"raw_content": "kangaroo"}, "embedding": [4287]}
        with sqlite3.connect(temp_db_path) as db:
            db.execute("INSERT INTO exchanges (id, data) VALUES (?, ?)", ("saved", json.dumps(data)))
            assert db.execute("SELECT count(*) FROM exchanges_fts WHERE exchanges_fts MATCH '4287'").fetchone() == (1,)

        adapter = SQLiteStorageAdapter(temp_db_path)
        assert await adapter.read("exchanges", "saved") == data
        assert await adapter.query("exchanges", {"$text": {"$search": "kangaroo"}}) == [data]
        assert await adapter.query("exchanges", {"$text": {"$search": "4287"}}) == []
        with sqlite3.connect(temp_db_path) as db:
            version = db.execute("PRAGMA schema_version").fetchone()
        adapter = SQLiteStorageAdapter(temp_db_path)
        with sqlite3.connect(temp_db_path) as db:
            assert db.execute("PRAGMA schema_version").fetchone() == version

        await adapter.write("exchanges", "saved", {"system_message": {"raw_content": "koala"}})
        assert await adapter.query("exchanges", {"$text": {"$search": "kangaroo"}}) == []
        assert len(await adapter.query("exchanges", {"$text": {"$search": "koala"}})) == 1

    def test_failed_backfill_preserves_legacy_search(self, legacy_exchanges_db, monkeypatch):
        path = legacy_exchanges_db
        saved = json.dumps({"content": "wombat"})
        schema = "SELECT type, name, sql FROM sqlite_master ORDER BY type, name"
        with sqlite3.connect(path) as db:
            db.execute("INSERT INTO exchanges (id, data) VALUES (?, ?)", ("saved", saved))
            old_schema = db.execute(schema).fetchall()

        connect = sqlite3.connect

        def deny_backfill(action, table, column, database, trigger):
            # Deny only the direct backfill insert, not FTS DDL or trigger writes.
            if action == sqlite3.SQLITE_INSERT and table == "exchanges_fts" and trigger is None:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        def interrupted_connect(*args, **kwargs):
            db = connect(*args, **kwargs)
            db.set_authorizer(deny_backfill)
            return db

        with monkeypatch.context() as patch:
            patch.setattr(sqlite3, "connect", interrupted_connect)
            with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
                SQLiteStorageAdapter(path)

        # Reopen like the old adapter: search reads data directly from the FTS table.
        with sqlite3.connect(path) as db:
            def search(term):
                return db.execute(
                    "SELECT data FROM exchanges_fts WHERE exchanges_fts MATCH ?", (term,)
                ).fetchall()

            assert db.execute(schema).fetchall() == old_schema
            assert db.execute("SELECT id, data FROM exchanges").fetchall() == [("saved", saved)]
            assert search("wombat") == [(saved,)]
            added = json.dumps({"content": "koala"})
            db.execute("INSERT INTO exchanges (id, data) VALUES (?, ?)", ("new", added))
            assert search("koala") == [(added,)]
            revised = json.dumps({"content": "echidna"})
            db.execute("UPDATE exchanges SET data = ? WHERE id = 'new'", (revised,))
            assert search("koala") == []
            assert search("echidna") == [(revised,)]
            db.execute("DELETE FROM exchanges WHERE id = 'new'")
            assert search("echidna") == []
            assert search("wombat") == [(saved,)]

    def test_migrated_index_reopens_while_another_connection_is_writing(self, temp_db_path):
        SQLiteStorageAdapter(temp_db_path)
        with sqlite3.connect(temp_db_path) as writer:
            writer.execute("BEGIN IMMEDIATE")
            SQLiteStorageAdapter(temp_db_path)
