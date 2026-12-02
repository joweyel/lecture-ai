from typing import Any

from fastapi import APIRouter, HTTPException, status
from langsmith import traceable

from api.dependencies import CurrentUserId
from config import settings
from db.session import SessionDep
from retrieval.generate import generate
from retrieval.prompts import variants
from retrieval.rag import RetrievalMode, RetrievedChunk, SearchConfig, search
from retrieval.rewrite import normalize_query
from schemas.chat import ChatRequest

router = APIRouter(prefix="/chat", tags=["chat"])


@router.post("")
@traceable
async def ask(
    session: SessionDep,
    user_id: CurrentUserId,
    chat_request: ChatRequest,
) -> dict[str, Any]:
    """Answer a question from the user's own material.

    Naive for now: retrieve, stuff the chunks into one prompt, generate. The
    answer is not stored, so `chat_answers` stays empty until the eval needs it.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user.
    chat_request: ChatRequest
        The question, the retrieval mode and the optional `top_k`.

    Returns
    -------
    dict[str, Any]
        The answer, and the sources it was given, in `[S1]` order.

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
    top_k = chat_request.top_k or SearchConfig().top_k
    candidates = chat_request.candidates or max(2 * top_k, 20)
    cfg = SearchConfig(
        top_k=top_k,
        # `search` rejects candidates below top_k, so clamp rather than 500
        candidates=max(candidates, top_k),
        mode=RetrievalMode(chat_request.retrieval_mode),
    )
    query = chat_request.question
    if chat_request.normalize_query:
        query = await normalize_query(chat_request.question)

    chunks: list[RetrievedChunk] = await search(
        session=session,
        user_id=user_id,
        query=query,
        cfg=cfg,
        document_ids=chat_request.document_ids,
        edition_id=chat_request.edition_id,
        course_id=chat_request.course_id,
    )
    answer: str = await generate(
        chat_request.question, chunks, chat_request.prompt_variant
    )
    return {
        "answer": answer,
        "retrieval_mode": cfg.mode,
        "model": chat_request.model or settings.CHAT_MODEL,
        "prompt_variant": chat_request.prompt_variant,
        "query": query,
        "top_k": cfg.top_k,
        "candidates": cfg.candidates,
        "sources": chunks,
    }
