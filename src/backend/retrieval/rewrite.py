import logging

from langchain_core.messages import AIMessage
from langsmith import traceable

from retrieval.generate import get_chat_model
from retrieval.prompts import rewrite_prompt

logger = logging.getLogger(__name__)


@traceable
async def normalize_query(query: str) -> str:
    """Rewrite a question into a search query before it is embedded.

    Strips greetings, urgency and anything else the embedding should not see.
    The result goes to `search`, while `generate` still answers the question
    as it was asked.

    Parameters
    ----------
    query : str
        The question as the user typed it.

    Returns
    -------
    str
        The rewritten query, or the question unchanged if the model returned
        nothing.
    """
    response: AIMessage = await get_chat_model().ainvoke(
        [
            ("system", rewrite_prompt()),
            ("human", query),
        ]
    )
    normalized_query = str(response.content).strip()
    if not normalized_query:
        logger.info("normalize_query: empty reply, kept the original")
        return query

    logger.info(f"normalize_query: {query!r} -> {normalized_query!r}")
    return normalized_query
