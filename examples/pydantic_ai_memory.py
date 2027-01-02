"""PydanticAI agent with persistent Memorg memory.

Install: pip install "pydantic-ai-slim[openai]==1.30.1"

Environment variables:
    OPENAI_API_KEY: Required OpenAI API key.
    PYDANTIC_AI_MODEL: Optional agent model.
        Defaults to openai:gpt-4o-mini.
"""

import asyncio
import os
from dataclasses import dataclass

from openai import AsyncOpenAI
from pydantic_ai import Agent, RunContext

from memorg.main import MemorgSystem
from memorg.storage.sqlite_storage import SQLiteStorageAdapter
from memorg.vector_store.usearch_vector_store import USearchVectorStore


@dataclass
class Deps:
    system: MemorgSystem
    user_id: str


agent = Agent(
    deps_type=Deps,
    system_prompt=(
        "Use remember to store user preferences. "
        "Use recall before answering questions that depend "
        "on previously stored preferences."
    ),
)


@agent.tool
async def remember(
    ctx: RunContext[Deps], text: str, tags: list[str]
) -> str:
    """Store a preference for the current user."""
    user_tag = f"user:{ctx.deps.user_id}"
    safe_tags = [tag for tag in tags if not tag.startswith("user:")]

    await ctx.deps.system.create_memory_item(
        content=text,
        item_type="document",
        tags=[user_tag, *safe_tags],
    )
    return "Memory saved."


@agent.tool
async def recall(ctx: RunContext[Deps], query: str) -> list[str]:
    """Retrieve relevant memories belonging to the current user."""
    user_tag = f"user:{ctx.deps.user_id}"

    results = await ctx.deps.system.search_memory(
        query=query,
        item_types=["document"],
        tags=[user_tag],
        limit=10,
    )

    return [result.entity.content for result in results]


async def main():
    model = os.getenv("PYDANTIC_AI_MODEL", "openai:gpt-4o-mini")

    async with AsyncOpenAI() as client:
        system = MemorgSystem(
            storage=SQLiteStorageAdapter("pydantic_ai_memory.db"),
            vector_store=USearchVectorStore("pydantic_ai_memory.db"),
            openai_client=client,
        )

        deps = Deps(system=system, user_id="demo-user")

        first = await agent.run(
            "Remember that I'm vegetarian.",
            deps=deps,
            model=model,
        )
        print(first.output)

        second = await agent.run(
            "Suggest a dinner.",
            deps=deps,
            model=model,
        )
        print(second.output)


if __name__ == "__main__":
    asyncio.run(main())
