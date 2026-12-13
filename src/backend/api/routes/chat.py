from time import perf_counter
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, status
from langchain_core.messages import AIMessage
from langchain_core.messages.ai import UsageMetadata
from langsmith import traceable
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.dependencies import CurrentUserId
from config import settings
from db.session import SessionDep
from models.chat import ChatAnswers
from retrieval.generate import generate
from retrieval.prompts import variants
from retrieval.rag import RetrievalMode, RetrievedChunk, SearchConfig, search
from retrieval.rewrite import normalize_query
from schemas.chat import ChatRequest

router = APIRouter(prefix="/chat", tags=["chat"])


async def conversation_history(
    session: AsyncSession,
    conversation_id: UUID,
    user_id: UUID,
    limit: int = 5,
) -> list[tuple[str, str]]:
    """Read the most recent question-and-answer pairs of one conversation.

    The history lives in `chat_answers` rather than a store of its own, so the
    rows the eval reads and the rows a follow-up sees are the same rows. Kept
    in one function: swapping it for a LangGraph checkpointer later is then
    deleting this, not hunting a `SELECT` inlined across the handler.

    Parameters
    ----------
    session: AsyncSession
        The database session.
    conversation_id: UUID
        Which conversation to read.
    user_id: UUID
        Whose conversation it must be. Not optional: without it a guessed
        `conversation_id` reads somebody else's history.
    limit: int
        How many pairs to read, counting back from the newest.

    Returns
    -------
    list[tuple[str, str]]
        `(question, answer)`, oldest first, so the list reads as a transcript.
        Empty on the first question of a conversation.
    """
    rows = await session.execute(
        select(ChatAnswers.question, ChatAnswers.answer)
        .where(
            ChatAnswers.conversation_id == conversation_id,
            ChatAnswers.user_id == user_id,
        )
        # newest first, then reversed below: LIMIT has to cut the oldest
        .order_by(ChatAnswers.created_at.desc())
        .limit(limit)
    )
    history: list[tuple[str, str]] = [
        (question, answer) for question, answer in rows.all()
    ]
    return history[::-1]


@router.post("")
@traceable
async def ask(
    session: SessionDep,
    user_id: CurrentUserId,
    chat_request: ChatRequest,
) -> dict[str, Any]:
    """Answer a question from the user's own material.

    Naive for now: retrieve, stuff the chunks into one prompt, generate. Every
    answer is stored in `chat_answers` with the settings that produced it, so
    the eval reads rows rather than re-running the pipeline.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user.
    chat_request: ChatRequest
        The question, plus every optional lever: `conversation_id`,
        `retrieval_mode`, `model`, `prompt_variant`, `normalize_query`,
        `top_k`, `candidates` and the scope as `document_ids`, `edition_id`
        or `course_id`.

    Returns
    -------
    dict[str, Any]
        The stored row's `id`, the `conversation_id` it belongs to, the answer,
        the sources it was given in `[S1]` order, and the settings that
        produced it: `retrieval_mode`, `model`, `prompt_variant`,
        `search_query`, `top_k` and `candidates`.

    Raises
    ------
    HTTPException
        422 if `prompt_variant` is not a variant the loaded file offers.
    """
    if chat_request.prompt_variant not in variants():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"prompt_variant must be one of {variants()}",
        )

    # SearchConfig has slots, so the default lives on an instance, not the class
    top_k: int = chat_request.top_k or SearchConfig().top_k
    candidates: int = chat_request.candidates or max(2 * top_k, 20)
    cfg = SearchConfig(
        top_k=top_k,
        # `search` rejects candidates below top_k, so clamp rather than 500
        candidates=max(candidates, top_k),
        mode=RetrievalMode(chat_request.retrieval_mode),
    )
    # None starts a new conversation, the client echoes this back next turn
    conversation_id: UUID = chat_request.conversation_id or uuid4()

    # measures the whole pipeline, so it is comparable across retrieval modes
    started: float = perf_counter()

    # read before the rewrite, which needs it to resolve "it" and "das" into
    # whatever the previous answer was about
    history: list[tuple[str, str]] = await conversation_history(
        session=session,
        conversation_id=conversation_id,
        user_id=user_id,
    )

    query: str = chat_request.question
    if chat_request.normalize_query:
        query: str = await normalize_query(chat_request.question, history)

    chunks: list[RetrievedChunk] = await search(
        session=session,
        user_id=user_id,
        query=query,
        cfg=cfg,
        document_ids=chat_request.document_ids,
        edition_id=chat_request.edition_id,
        course_id=chat_request.course_id,
    )
    response: AIMessage = await generate(
        chat_request.question,
        chunks,
        chat_request.prompt_variant,
        chat_request.model,
        history=history,
    )
    latency_ms = int((perf_counter() - started) * 1000)

    answer: str = str(response.content)
    # normalized across providers, unlike `response_metadata["token_usage"]`
    usage: UsageMetadata | dict[str, int] = response.usage_metadata or {}
    # what answered, not what was asked for: `gpt-4o-mini-2024-07-18`
    model: str = response.response_metadata.get(
        "model_name", chat_request.model or settings.CHAT_MODEL
    )

    row = ChatAnswers(
        user_id=user_id,
        conversation_id=conversation_id,
        question=chat_request.question,
        search_query=query,
        answer=answer,
        retrieval_mode=cfg.mode,
        model=model,
        prompt_variant=chat_request.prompt_variant,
        normalize_query=chat_request.normalize_query,
        retrieved_chunk_ids=[chunk.chunk_id for chunk in chunks],
        input_tokens=usage.get("input_tokens"),
        output_tokens=usage.get("output_tokens"),
        latency_ms=latency_ms,
    )
    session.add(row)
    await session.commit()

    return {
        "id": row.id,
        "conversation_id": conversation_id,
        "answer": answer,
        "retrieval_mode": cfg.mode,
        "model": model,
        "prompt_variant": chat_request.prompt_variant,
        "search_query": query,
        "top_k": cfg.top_k,
        "candidates": cfg.candidates,
        "sources": chunks,
    }
