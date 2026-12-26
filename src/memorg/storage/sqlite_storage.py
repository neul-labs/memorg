import sqlite3
import json
import logging
from typing import Dict, Any, List, Optional
import aiosqlite
from datetime import datetime, timezone
from .storage_adapter import StorageAdapter
from ..models import Session, Conversation, Topic, Exchange, Entity, SearchResult, Message, ParsedContent

logger = logging.getLogger(__name__)

class DateTimeEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        # Handle our custom model classes
        if isinstance(obj, (Session, Conversation, Topic, Exchange, Entity, SearchResult, Message, ParsedContent)):
            return obj.__dict__
        return super().default(obj)

class SQLiteStorageAdapter(StorageAdapter):
    def __init__(self, db_path: str = "memorg.db"):
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        """Initialize the SQLite database with necessary tables."""
        collections = ("sessions", "conversations", "topics", "exchanges", "custom_memory")
        with sqlite3.connect(self.db_path) as conn:
            # Reopening a migrated database must not compete with an active writer.
            if all(self._index_columns(conn, collection) == {"id", "content"} for collection in collections):
                return
            # Keep schema changes and the legacy-index backfill atomic.
            conn.execute("BEGIN IMMEDIATE")
            # Create main tables
            for collection in collections:
                conn.execute(f"""
                    CREATE TABLE IF NOT EXISTS {collection} (
                        id TEXT PRIMARY KEY,
                        data TEXT,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                
                self._init_search_index(conn, collection)

    @staticmethod
    def _index_columns(conn: sqlite3.Connection, collection: str) -> set[str]:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({collection}_fts)")}

    def _init_search_index(self, conn: sqlite3.Connection, collection: str) -> None:
        """Backfill indexes from source rows once; store only searchable text and a lookup ID."""
        index = f"{collection}_fts"
        columns = self._index_columns(conn, collection)
        if columns == {"id", "content"}:
            return

        # Version 0.2.0 indexes the serialized record (including metadata and embeddings).
        # Its triggers would still insert a third column into the replacement table.
        if columns:
            for event in ("ai", "ad", "au"):
                conn.execute(f"DROP TRIGGER IF EXISTS {collection}_{event}")
            conn.execute(f"DROP TABLE {index}")

        fields = ["content"]
        if collection == "exchanges":
            fields += ["user_message.raw_content", "system_message.raw_content"]
        elif collection in ("conversations", "topics"):
            fields += ["title", "summary"]

        def searchable_text(data: str) -> str:
            return " || ' ' || ".join(
                f"coalesce(json_extract({data}, '$.{field}'), '')" for field in fields
            )

        conn.execute(f"CREATE VIRTUAL TABLE {index} USING fts5(id UNINDEXED, content)")
        conn.execute(f"INSERT INTO {index} SELECT id, {searchable_text('data')} FROM {collection}")
        conn.execute(f"""
            CREATE TRIGGER {collection}_ai AFTER INSERT ON {collection}
            BEGIN
                INSERT INTO {index} (id, content) VALUES (new.id, {searchable_text('new.data')});
            END
        """)
        conn.execute(f"""
            CREATE TRIGGER {collection}_au AFTER UPDATE ON {collection}
            BEGIN
                UPDATE {index} SET id = new.id, content = {searchable_text('new.data')} WHERE id = old.id;
            END
        """)
        conn.execute(f"""
            CREATE TRIGGER {collection}_ad AFTER DELETE ON {collection}
            BEGIN
                DELETE FROM {index} WHERE id = old.id;
            END
        """)

    async def write(self, collection: str, id: str, data: Any) -> None:
        """Write data to the specified collection."""
        async with aiosqlite.connect(self.db_path) as db:
            # Convert data to JSON string using custom encoder
            data_json = json.dumps(data, cls=DateTimeEncoder)
            now = datetime.now(timezone.utc).isoformat()
            
            # Check if record exists
            async with db.execute(
                f"SELECT id FROM {collection} WHERE id = ?",
                (id,)
            ) as cursor:
                exists = await cursor.fetchone()
            
            if exists:
                # Update existing record
                await db.execute(
                    f"UPDATE {collection} SET data = ?, updated_at = ? WHERE id = ?",
                    (data_json, now, id)
                )
            else:
                # Insert new record
                await db.execute(
                    f"INSERT INTO {collection} (id, data, created_at, updated_at) VALUES (?, ?, ?, ?)",
                    (id, data_json, now, now)
                )
            
            await db.commit()

    async def read(self, collection: str, id: str) -> Optional[Any]:
        """Read data from the specified collection by ID."""
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                f"SELECT data FROM {collection} WHERE id = ?",
                (id,)
            ) as cursor:
                row = await cursor.fetchone()
                
            if row:
                return json.loads(row[0])
            return None

    async def query(self, collection: str, filter: Dict[str, Any]) -> List[Any]:
        """Query data from the specified collection with optional fulltext search."""
        async with aiosqlite.connect(self.db_path) as db:
            if "$text" in filter:
                # Perform fulltext search
                search_query = filter["$text"]["$search"]
                # Escape special characters and format for FTS5
                search_query = search_query.replace('"', '""').replace("'", "''")
                search_query = f'"{search_query}"'  # Wrap in quotes for exact phrase matching
                
                async with db.execute(
                    f"""
                    SELECT {collection}.data FROM {collection}_fts
                    JOIN {collection} ON {collection}.id = {collection}_fts.id
                    WHERE {collection}_fts MATCH ?
                    ORDER BY rank
                    """,
                    (search_query,)
                ) as cursor:
                    rows = await cursor.fetchall()
            else:
                # Regular query
                conditions = []
                params = []
                for key, value in filter.items():
                    # Compare JSON values on both sides: json_extract returns
                    # SQL values, so a JSON-encoded parameter must be decoded
                    # the same way or strings and numbers never match.
                    conditions.append(f"json_extract(data, '$.{key}') = json_extract(?, '$')")
                    params.append(json.dumps(value))
                
                query = f"SELECT data FROM {collection}"
                if conditions:
                    query += " WHERE " + " AND ".join(conditions)
                
                async with db.execute(query, params) as cursor:
                    rows = await cursor.fetchall()
            
            return [json.loads(row[0]) for row in rows]

    async def delete(self, collection: str, id: str) -> None:
        """Delete data from the specified collection."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                f"DELETE FROM {collection} WHERE id = ?",
                (id,)
            )
            await db.commit()

    async def vacuum(self) -> None:
        """Physically remove deleted data from the database file.

        SQLite keeps deleted rows in free pages, and FTS5 keeps deleted terms
        in its index until segments are merged, so text from deleted rows can
        stay readable in the file. This merges the full-text indexes and
        rewrites the file. It locks the database while it runs.
        """
        async with aiosqlite.connect(self.db_path) as db:
            for collection in ["sessions", "conversations", "topics", "exchanges", "custom_memory"]:
                await db.execute(
                    f"INSERT INTO {collection}_fts({collection}_fts) VALUES ('optimize')"
                )
            await db.commit()
            await db.execute("VACUUM")

    async def get_stats(self) -> Dict[str, int]:
        """Get storage statistics."""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                stats = {
                    "active_items": 0,
                    "compressed_items": 0
                }
                
                # Count items in each collection
                for collection in ["sessions", "conversations", "topics", "exchanges"]:
                    async with db.execute(f"SELECT COUNT(*) FROM {collection}") as cursor:
                        count = (await cursor.fetchone())[0]
                        stats["active_items"] += count
                
                return stats
        except Exception as e:
            logger.error("Error getting storage stats: %s", e)
            return {
                "active_items": 0,
                "compressed_items": 0
            } 