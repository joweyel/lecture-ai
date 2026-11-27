import logging
from collections.abc import Sequence
from functools import lru_cache

from langchain_openai import ChatOpenAI

from config import settings
from retrieval.rag import RetrievedChunk

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a lecture mentor. Answer the question using only the
numbered sources below. Cite the sources you used inline as [S1], [S2].

If the sources do not contain the answer, say so plainly and do not fall back
on your own knowledge. Answer in the language of the question."""


@lru_cache
def get_chat_model() -> ChatOpenAI:
    """Build the configured chat model, cached so the client is reused.

    Returns
    -------
    ChatOpenAI
        The chat model named by `CHAT_MODEL`.
    """
    logger.info(f"get_chat_model: building {settings.CHAT_MODEL}")
    return ChatOpenAI(
        model=settings.CHAT_MODEL,
        temperature=settings.CHAT_TEMPERATURE,
        api_key=settings.OPENAI_API_KEY,
    )


def build_context(chunks: Sequence[RetrievedChunk]) -> str:
    """Render retrieved chunks as numbered sources for the prompt.

    Parameters
    ----------
    chunks : Sequence[RetrievedChunk]
        The retrieved chunks, best first.

    Returns
    -------
    str
        One block per chunk, labelled `[S1]`, `[S2]` and so on. The label is
        positional and only valid for the request that built it.
    """
    blocks: list[str] = []
    for position, chunk in enumerate(chunks, start=1):
        pages = ", ".join(str(page) for page in chunk.pages) or "?"
        blocks.append(
            f"[S{position}] {chunk.document_title}, p. {pages}\n{chunk.content}"
        )
    return "\n\n".join(blocks)


async def generate(question: str, chunks: Sequence[RetrievedChunk]) -> str:
    """Answer a question from the retrieved chunks.

    Parameters
    ----------
    question : str
        The question, in the language of the material.
    chunks : Sequence[RetrievedChunk]
        The retrieved chunks. Empty runs without retrieval, which is the
        baseline rather than a failure.

    Returns
    -------
    str
        The answer, with inline `[S1]` labels pointing at the sources.
    """
    context = build_context(chunks) or "No sources were retrieved."
    messages = [
        ("system", SYSTEM_PROMPT),
        ("human", f"Sources:\n\n{context}\n\nQuestion: {question}"),
    ]
    response = await get_chat_model().ainvoke(messages)
    return str(response.content)
