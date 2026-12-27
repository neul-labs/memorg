# Data Handling and Privacy

This page answers three questions: what leaves your process, what is stored locally, and how to erase a user's data.

## What leaves the process

memorg sends text to the model provider configured for it (`MemorgSystem`, `OPENAI_API_KEY` / OpenAI-compatible or Azure endpoints):

- **Embeddings**: conversation text, memory item content and search queries are sent to the embeddings model (`SimpleEmbedding` / `OpenAI` embeddings) to build vectors.
- **Summarisation**: when progressive summarisation or context optimisation is enabled, chunk text is sent to the chat model to produce summaries.

No telemetry or analytics data is collected by memorg itself: there are no HTTP calls to any endpoint other than the configured model provider. If you do not configure a model client, no network calls are made.

## What is stored locally

- **SQLite database** (`db_path`, default `memorg.db`): sessions, conversations, topics, exchanges, messages, memory items, metadata and text content, in plaintext.
- **USearch index** (`vector_store` files next to the database): embeddings and the `text_content` column needed for vector results.
- **Vector metadata table** inside SQLite (`vector_metadata`): string ids, metadata JSON and text content.

Encryption at rest is left to the filesystem or volume (for example full-disk encryption); memorg does not encrypt the files itself.

## Erasing data

`MemorgSystem` exposes permanent erasure that removes records and their vectors:

```python
from memorg.main import MemorgSystem

system = MemorgSystem(client=client, db_path="memorg.db")

report = await system.forget_conversation("conversation-id")
report = await system.forget_session("session-id")
report = await system.forget_user("user-id")

print(report.deleted, report.vectors_removed)
```

For a single generic memory item, `memory_store.delete(item_id)` removes both the stored row and its vector index entry. The MCP server exposes the same erasure as `forget_conversation`, `forget_session` and `forget_user`.
