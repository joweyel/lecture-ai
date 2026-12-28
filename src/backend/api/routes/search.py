from fastapi import APIRouter

from api.dependencies import CurrentUserId
from db.session import SessionDep
from retrieval.rag import RetrievedChunk, SearchConfig, config_for, search
from retrieval.rewrite import normalize_query
from schemas.chat import SearchRequest

router = APIRouter(prefix="/search", tags=["retrieval"])


@router.post("")
async def search_chunks(
    session: SessionDep,
    user_id: CurrentUserId,
    search_request: SearchRequest,
) -> list[RetrievedChunk]:
    """Retrieve the chunks most likely to answer a question, without generating.

    Takes the same retrieval settings as `/chat`, plus `source_types`, and
    stops before generating. What one call costs depends on those settings:
    `normalize_query` rewrites the question with the chat model first, a
    dense or hybrid search embeds, and `rerank` runs the cross encoder.

    `vector_rank` and `text_rank` on each result say which half of a hybrid
    search found the chunk.

    There is no conversation here, so a question is never resolved against
    earlier turns the way `/chat` resolves a follow-up.

    Parameters
    ----------
    session : SessionDep
        The database session.
    user_id : CurrentUserId
        The ID of the current user.
    search_request : SearchRequest
        The question and the settings to run it under.

    Returns
    -------
    list[RetrievedChunk]
        Best first. Empty when nothing matches, and for `retrieval_mode`
        `none`, which is the no-retrieval baseline.
    """
    cfg: SearchConfig = config_for(
        top_k=search_request.top_k,
        candidates=search_request.candidates,
        mode=search_request.retrieval_mode,
        rerank=search_request.rerank,
    )
    query: str = search_request.question
    if search_request.normalize_query:
        query = await normalize_query(query)

    return await search(
        session=session,
        user_id=user_id,
        query=query,
        cfg=cfg,
        document_ids=search_request.document_ids,
        source_types=search_request.source_types,
        edition_id=search_request.edition_id,
        course_id=search_request.course_id,
        weeks=search_request.weeks,
    )
