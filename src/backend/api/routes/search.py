from fastapi import APIRouter

from api.dependencies import CurrentUserId
from db.session import SessionDep
from retrieval.rag import RetrievedChunk, search

router = APIRouter(prefix="/search", tags=["retrieval"])


@router.get("")
async def search_chunks(
    session: SessionDep,
    user_id: CurrentUserId,
    question: str,
) -> list[RetrievedChunk]:
    """Retrieve the chunks most likely to answer a question, without generating.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user.
    question: str
        The question to search for.

    Returns
    -------
    list[RetrievedChunk]
        Best first. Empty when nothing matches.
    """
    return await search(session=session, user_id=user_id, query=question)
