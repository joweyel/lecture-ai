import logging
from collections.abc import Sequence
from functools import lru_cache

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
)
from langchain_openai import ChatOpenAI

from config import settings
from retrieval.prompts import system_prompt
from retrieval.rag import RetrievedChunk

logger = logging.getLogger(__name__)


@lru_cache
def get_chat_model(
    model: str | None = None,
    temperature: float | None = None,
) -> ChatOpenAI:
    """Build a chat model, cached per argument.

    Both arguments are part of the cache key, so a second temperature builds
    its own client instead of reusing the first one.

    Parameters
    ----------
    model : str | None
        Which model to build. None falls back to `CHAT_MODEL`.
    temperature : float | None
        How the model samples. None falls back to `CHAT_TEMPERATURE`.

    Returns
    -------
    ChatOpenAI
        The requested chat model.
    """
    name: str = model or settings.CHAT_MODEL
    # `is None`, not `or`: 0.0 is falsy and is the value we use most
    if temperature is None:
        temperature = settings.CHAT_TEMPERATURE
    logger.info(f"get_chat_model: building {name} at temperature {temperature}")
    return ChatOpenAI(
        model=name,
        temperature=temperature,
        api_key=settings.OPENAI_API_KEY,
    )


def build_context(chunks: Sequence[RetrievedChunk], start: int = 1) -> str:
    """Render retrieved chunks as numbered sources for the prompt.

    Parameters
    ----------
    chunks : Sequence[RetrievedChunk]
        The retrieved chunks, best first.
    start : int, default 1
        Which number to label from. The agent passes how many sources it has
        already handed out, so a second search does not reuse `[S1]`.

    Returns
    -------
    str
        One block per chunk, labelled `[S1]`, `[S2]` and so on. The label is
        positional and only valid for the request that built it.
    """
    blocks: list[str] = []
    for position, chunk in enumerate(chunks, start=start):
        pages = ", ".join(str(page) for page in chunk.pages) or "?"
        blocks.append(
            f"[S{position}] {chunk.document_title}, p. {pages}\n{chunk.content}"
        )
    return "\n\n".join(blocks)


async def generate(
    question: str,
    chunks: Sequence[RetrievedChunk],
    prompt_variant: str = "permissive",
    model: str | None = None,
    temperature: float | None = None,
    history: list[tuple[str, str]] | None = None,
) -> AIMessage:
    """Answer a question from the retrieved chunks.

    Parameters
    ----------
    question : str
        The question, in the language of the material.
    chunks : Sequence[RetrievedChunk]
        The retrieved chunks. Empty runs without retrieval, which is the
        baseline rather than a failure.
    prompt_variant : str, default "permissive"
        Which system prompt to use, one of `variants()`.
    model : str | None
        Which chat model answers. None falls back to `CHAT_MODEL`.
    temperature : float | None
        How it samples. None falls back to `CHAT_TEMPERATURE`.
    history : list[tuple[str, str]] | None
        Earlier `(question, answer)` pairs of this conversation, oldest first.
        None or empty is the first question of a conversation, and makes this
        identical to a call with no conversation at all.

    Returns
    -------
    AIMessage
        The answer with inline `[S1]` labels in `content`, the token counts in
        `usage_metadata`, and the model snapshot and `finish_reason` in
        `response_metadata`. The caller stores what it needs.

    Raises
    ------
    KeyError
        If the loaded prompt file has no such variant.
    """
    context: str = build_context(chunks) or "No sources were retrieved."
    messages: list[BaseMessage] = [SystemMessage(system_prompt(prompt_variant))]
    # the earlier pairs go in without their sources: re-sending those chunks
    # would grow the prompt by `top_k` blocks for every exchange
    for previous_question, previous_answer in history or []:
        messages += [HumanMessage(previous_question), AIMessage(previous_answer)]
    messages.append(HumanMessage(f"Sources:\n\n{context}\n\nQuestion: {question}"))
    return await get_chat_model(model, temperature).ainvoke(messages)
