"""Quick end-to-end tour of MemorgSystem.

Demonstrates creating a session, conversation, topic, and exchange, searching
context, checking memory usage, and storing/searching generic memory items.

Environment variables (read by ``memorg._runtime.make_system``):
    Default provider (``MEMORG_LLM_PROVIDER=openai``, or unset):
        - ``OPENAI_API_KEY`` (required)
        - ``OPENAI_BASE_URL`` (optional, for OpenAI-compatible endpoints)
        - ``MEMORG_CHAT_MODEL`` / ``MEMORG_EMBEDDING_MODEL`` /
          ``MEMORG_EMBEDDING_DIM`` (optional overrides)

    Azure OpenAI (``MEMORG_LLM_PROVIDER=azure``):
        - ``AZURE_OPENAI_API_KEY``
        - ``AZURE_OPENAI_ENDPOINT``
        - ``AZURE_OPENAI_API_VERSION``
        - ``AZURE_OPENAI_CHAT_DEPLOYMENT``
        - ``AZURE_OPENAI_EMBEDDING_DEPLOYMENT``
"""

import asyncio
import logging

from memorg._runtime import make_system

logger = logging.getLogger(__name__)


async def main() -> None:
    logger.info("Starting MemorgSystem quick tour")
    system = make_system("memorg.db")
    logger.info("MemorgSystem initialized")

    # Demonstrate session creation
    session = await system.create_session("user123", {"max_tokens": 4096})
    logger.info("Created session: %s", session.id)

    # Demonstrate conversation creation
    conversation = await system.start_conversation(session.id)
    logger.info("Started conversation: %s", conversation.id)

    # Demonstrate topic creation
    topic = await system.context_store.create_topic(
        conversation.id, "Initial Discussion"
    )
    logger.info("Created topic: %s", topic.id)

    # Demonstrate adding an exchange
    exchange = await system.add_exchange(
        topic.id,
        "Hello, how can you help me?",
        "I'm here to assist you with any questions or tasks you have.",
    )
    logger.info("Added exchange: %s", exchange.id)

    # Demonstrate context search
    results = await system.search_context("help")
    logger.info("Search results count: %d", len(results))

    # Demonstrate memory usage tracking
    memory_usage = await system.get_memory_usage()
    logger.info("Memory usage: %s", memory_usage)

    # Demonstrate generic memory capabilities
    document_item = await system.create_memory_item(
        content="This is a research document about AI advancements.",
        item_type="document",
        parent_id=topic.id,
        metadata={"author": "Research Team", "category": "AI"},
        tags=["research", "AI", "document"],
    )
    logger.info("Created document item: %s", document_item.id)

    memory_results = await system.search_memory(
        query="AI research",
        item_types=["document"],
        tags=["research"],
        limit=5,
    )
    logger.info("Memory search results count: %d", len(memory_results))
    logger.info("Quick tour completed successfully")


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    asyncio.run(main())
