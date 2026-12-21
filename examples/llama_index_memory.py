"""Run with poetry run python examples/llama_index_memory.py after installing the extra."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from llama_index.core.llms import ChatMessage
from llama_index.core.memory import Memory

from memorg.integrations.llama_index import MemorgMemoryBlock
from memorg.main import MemorgSystem
from memorg.storage.sqlite_storage import SQLiteStorageAdapter
from memorg.vector_store.usearch_vector_store import USearchVectorStore


async def main():
    # Stand in for embeddings, entity extraction and tokenization offline.
    client = AsyncMock()

    def embed(*, input, **kwargs):
        vector = [1., 0.] if "tea" in input else [0., 1.]
        return SimpleNamespace(data=[SimpleNamespace(embedding=vector)])

    client.embeddings.create.side_effect = embed
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="[]"))]
    )
    with TemporaryDirectory() as folder:
        path = str(Path(folder) / "memory.db")
        with patch("tiktoken.encoding_for_model", return_value=SimpleNamespace(encode=str.split)):
            system = MemorgSystem(SQLiteStorageAdapter(path), USearchVectorStore(path, vector_dim=2),
                                  client)
        memory = Memory.from_defaults(
            session_id="alice", token_limit=80, token_flush_size=16, tokenizer_fn=str.split,
            memory_blocks=[MemorgMemoryBlock(system=system, max_results=1)],
        )
        await memory.aput_messages([
            ChatMessage(role="user", content="My favorite tea is jasmine."),
            ChatMessage(role="assistant", content="I'll remember that."),
        ])
        for i in range(10):
            await memory.aput_messages([
                ChatMessage(role="user", content=f"Tell me about number {i}"),
                ChatMessage(role="assistant", content="It is an integer."),
            ])
        for message in await memory.aget(input="Which tea do I like?"):
            print(message.role.value, message.content)


if __name__ == "__main__":
    asyncio.run(main())
