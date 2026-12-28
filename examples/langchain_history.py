"""
Chat with memorg as the LangChain message history, then search it.

Needs the langchain extra and an OpenAI key:

    pip install "memorg[langchain]"
    export OPENAI_API_KEY=...
    python examples/langchain_history.py
"""

import asyncio

from langchain_core.messages import AIMessage, HumanMessage, convert_to_openai_messages
from openai import AsyncOpenAI

from memorg import MemorgSystem
from memorg.integrations.langchain import MemorgChatMessageHistory, MemorgRetriever
from memorg.storage.sqlite_storage import SQLiteStorageAdapter
from memorg.vector_store.usearch_vector_store import USearchVectorStore


async def main():
    system = MemorgSystem(
        storage=SQLiteStorageAdapter("langchain_example.db"),
        vector_store=USearchVectorStore("langchain_example.db"),
        openai_client=AsyncOpenAI(),
    )
    session = await system.create_session("user123", {})
    history = MemorgChatMessageHistory(system, session.id)

    for question in ["My favourite drink is green tea.", "What is my favourite drink?"]:
        await history.aadd_messages([HumanMessage(question)])
        # Any LangChain chat model works here: await model.ainvoke(messages)
        reply = await system.llm.chat(
            convert_to_openai_messages(await history.aget_messages()),
            model=system.chat_model,
        )
        await history.aadd_messages([AIMessage(reply)])
        print(f"Human: {question}\nAI: {reply}\n")

    retriever = MemorgRetriever(system=system, session_id=session.id, k=2)
    for document in await retriever.ainvoke("favourite drink"):
        print(document.page_content)

    await history.aclear()


if __name__ == "__main__":
    asyncio.run(main())
