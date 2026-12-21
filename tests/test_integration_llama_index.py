"""Offline checks for the optional LlamaIndex integration."""

from types import SimpleNamespace

import pytest

pytest.importorskip("llama_index.core")
from llama_index.core.llms import ChatMessage
from llama_index.core.memory import Memory

from memorg.integrations.llama_index import MemorgMemoryBlock
from memorg.main import MemorgSystem
from memorg.storage.sqlite_storage import SQLiteStorageAdapter
from memorg.vector_store.usearch_vector_store import USearchVectorStore


@pytest.fixture
def block(tmp_path, mock_openai_client, monkeypatch):
    monkeypatch.setattr("tiktoken.encoding_for_model", lambda _: SimpleNamespace(encode=str.split))
    monkeypatch.setattr("memorg.integrations.llama_index.get_tokenizer", lambda: str.split)

    def embed(*, input, **kwargs):
        vector = [1., 0.] if "tea" in input else [0., 1.]
        return SimpleNamespace(data=[SimpleNamespace(embedding=vector)])

    mock_openai_client.embeddings.create.side_effect = embed
    mock_openai_client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="[]"))]
    )
    path = str(tmp_path / "memory.db")
    system = MemorgSystem(SQLiteStorageAdapter(path), USearchVectorStore(path, vector_dim=2),
                          mock_openai_client)
    return MemorgMemoryBlock(system=system)


def turn(user, answer):
    return [ChatMessage(role="user", content=user),
            ChatMessage(role="assistant", content=answer)]


async def test_pairs_and_truncation(block):
    await block.aput(turn("tea", "green") + turn("coffee", "black"), session_id="alice")
    storage = block.system.context_store.storage
    assert len(await storage.query("exchanges", {})) == 2
    assert "system" not in block.model_dump()
    text = await block.aget(turn("tea", "?"), session_id="alice")
    assert text.index("green") < text.index("black")
    shorter = await block.atruncate(text, 1)
    assert "green" in shorter and "black" not in shorter
    assert await block.atruncate(shorter, 1) is None


async def test_skip_incomplete_turns(block):
    user, assistant = turn("tea", "green")
    await block.aput([ChatMessage(role="system", content="ignore"), user,
                      ChatMessage(role="tool", content="ignore"), assistant]
                     + turn(" ", "skip") + turn("skip", ""), session_id="alice")
    assert len(await block.system.context_store.storage.query("exchanges", {})) == 1


async def test_session_isolation(block):
    await block.aput(turn("tea", "private"), session_id="alice")
    await block.aput(turn("coffee", "public"), session_id="bob")
    reopened = MemorgMemoryBlock(system=block.system, max_results=1)
    query = [ChatMessage(role="user", content="tea")]
    assert "private" in await reopened.aget(query, session_id="alice")
    bob = await reopened.aget(query, session_id="bob")
    assert "public" in bob and "private" not in bob
    assert await reopened.aget(query) == ""
    assert await reopened.aget([], session_id="alice") == ""
    assert await reopened.aget(turn("", " "), session_id="alice") == ""
    assert await block.system.search_context("tea", session_ids=[]) == []


async def test_memory_flush(block):
    block.format_template = "Remembered {content}"
    block.max_results = 1
    memory = Memory.from_defaults(session_id="alice", memory_blocks=[block],
                                  token_limit=80, token_flush_size=16,
                                  tokenizer_fn=str.split)
    await memory.aput_messages(turn("I prefer tea", "green"))
    for i in range(10):
        await memory.aput_messages(turn(f"Tell me about number {i}", "It is an integer"))
    messages = await memory.aget(input="tea")
    assert any("Remembered User: I prefer tea" in (m.content or "") for m in messages)


async def test_window_limit_and_repeated_flush(block, mock_openai_client, capsys):
    await block.aput(turn("coffee", "black"), session_id="alice")
    await block.aput(turn("tea", "green"), session_id="alice")
    block.retrieval_context_window = 1
    block.max_results = 1
    text = await block.aget(turn("tea", "coffee"), session_id="alice")
    assert "black" in text and "green" not in text
    assert mock_openai_client.embeddings.create.call_args.kwargs["input"] == "coffee"
    assert len(await block.system.context_store.storage.query("sessions", {})) == 1
    assert capsys.readouterr().out == ""
