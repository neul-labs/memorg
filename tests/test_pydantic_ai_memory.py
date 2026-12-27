from unittest.mock import Mock

import pytest

pytest.importorskip("pydantic_ai")

from pydantic_ai import models
from pydantic_ai.models.test import TestModel
from pydantic_ai.messages import ToolCallPart, ToolReturnPart

from examples.pydantic_ai_memory import Deps, agent
from memorg.main import MemorgSystem
from memorg.storage.sqlite_storage import SQLiteStorageAdapter
from memorg.vector_store.usearch_vector_store import USearchVectorStore


class MemoryTestModel(TestModel):
    def gen_tool_args(self, tool_def):
        if tool_def.name == "remember":
            return {
                "text": "My dinner preference is vegetarian food",
                "tags": ["dinner", "preference"],
            }
        if tool_def.name == "recall":
            return {"query": "dinner preference"}
        return super().gen_tool_args(tool_def)


@pytest.mark.asyncio
async def test_remember_and_recall_user_isolation(
    tmp_path, mock_openai_client, monkeypatch
):
    monkeypatch.setattr(models, "ALLOW_MODEL_REQUESTS", False)

    embedding = Mock()
    embedding.data = [Mock(embedding=[0.1] * 1536)]
    mock_openai_client.embeddings.create.return_value = embedding

    response = Mock()
    response.choices = [Mock()]
    response.choices[0].message.content = "[]"
    mock_openai_client.chat.completions.create.return_value = response

    db_path = str(tmp_path / "memory.db")

    system = MemorgSystem(
        storage=SQLiteStorageAdapter(db_path),
        vector_store=USearchVectorStore(db_path, vector_dim=1536),
        openai_client=mock_openai_client,
    )

    deps = Deps(system=system, user_id="alice")

    remembered = await agent.run(
        "Remember that I am vegetarian.",
        deps=deps,
        model=MemoryTestModel(call_tools=["remember"]),
    )

    calls = [
        part
        for message in remembered.all_messages()
        for part in message.parts
        if isinstance(part, ToolCallPart)
        and part.tool_name == "remember"
    ]

    assert calls
    saved_text = calls[0].args_as_dict()["text"]
    assert saved_text == "My dinner preference is vegetarian food"

    other_text = "My dinner preference is chicken"

    await system.create_memory_item(
        content=other_text,
        item_type="document",
        tags=["user:bob"],
    )

    all_memories = await system.search_memory(
        query="dinner preference",
        item_types=["document"],
        limit=10,
    )

    contents = [result.entity.content for result in all_memories]
    assert saved_text in contents
    assert other_text in contents

    recalled = await agent.run(
        "Recall my dinner preference.",
        deps=deps,
        model=MemoryTestModel(call_tools=["recall"]),
    )

    returns = [
        part.content
        for message in recalled.all_messages()
        for part in message.parts
        if isinstance(part, ToolReturnPart)
        and part.tool_name == "recall"
    ]

    assert returns
    assert saved_text in returns[0]
    assert other_text not in returns[0]
