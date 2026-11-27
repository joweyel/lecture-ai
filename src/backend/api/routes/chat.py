from typing import Any

from fastapi import APIRouter
from langsmith import traceable

from api.dependencies import CurrentUserId
from config import settings
from db.session import SessionDep
from retrieval.generate import generate
from retrieval.rag import RetrievalMode, RetrievedChunk, SearchConfig, search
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
    """
    # SearchConfig has slots, so the default lives on an instance, not the class
    top_k = chat_request.top_k or SearchConfig().top_k
    candidates = chat_request.candidates or max(2 * top_k, 20)
    cfg = SearchConfig(
        top_k=top_k,
        # `search` rejects candidates below top_k, so clamp rather than 500
        candidates=max(candidates, top_k),
        mode=RetrievalMode(chat_request.retrieval_mode),
    )
    chunks: list[RetrievedChunk] = await search(
        session=session,
        user_id=user_id,
        query=chat_request.question,
        cfg=cfg,
        document_ids=chat_request.document_ids,
        edition_id=chat_request.edition_id,
        course_id=chat_request.course_id,
    )
    answer: str = await generate(chat_request.question, chunks)
    return {
        "answer": answer,
        "retrieval_mode": cfg.mode,
        "model": chat_request.model or settings.CHAT_MODEL,
        "top_k": cfg.top_k,
        "candidates": cfg.candidates,
        "sources": chunks,
    }
