"""Quick tour of MemorgSystem.

Reads the model provider configuration from the environment (for example
OPENAI_API_KEY, or an OpenAI-compatible endpoint via the usual variables).
Run with: python examples/quick_tour.py
"""

import asyncio
import logging

from memorg._runtime import make_system


async def main():
    logging.basicConfig(level=logging.INFO)
    system = make_system("memorg.db")

    session = await system.create_session("user123", {"max_tokens": 4096})
    conversation = await system.start_conversation(session.id)
    topic = await system.context_store.create_topic(conversation.id, "Initial Discussion")
    await system.add_exchange(
        topic.id,
        "Hello, how can you help me?",
        "I'm here to assist you with any questions or tasks you have.",
    )
    print("Search results:", len(await system.search_context("help")))
    print("Memory usage:", await system.get_memory_usage())

    item = await system.create_memory_item(
        content="This is a research document about AI advancements.",
        item_type="document",
        parent_id=topic.id,
        metadata={"author": "Research Team", "category": "AI"},
        tags=["research", "AI", "document"],
    )
    print("Created item:", item.id)
    results = await system.search_memory(
        query="AI research", item_types=["document"], tags=["research"], limit=5
    )
    print("Memory search results:", len(results))


if __name__ == "__main__":
    asyncio.run(main())
