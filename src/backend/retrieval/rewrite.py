import logging

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langsmith import traceable

from retrieval.generate import get_chat_model
from retrieval.prompts import rewrite_prompt

logger = logging.getLogger(__name__)


@traceable
async def normalize_query(
    query: str,
    history: list[tuple[str, str]] | None = None,
) -> str:
    """Rewrite a question into a search query before it is embedded.

    Strips greetings, urgency and anything else the embedding should not see.
    Given a history, it also resolves references, so a follow-up is embedded
    as a question that stands on its own. The result goes to `search`, while
    `generate` still answers the question as it was asked.

    Parameters
    ----------
    query : str
        The question as the user typed it.
    history : list[tuple[str, str]] | None
        Earlier `(question, answer)` pairs of this conversation, oldest first.
        Without them a follow-up like "and how does it differ?" is embedded
        with no idea what "it" was.

    Returns
    -------
    str
        The rewritten query, or the question unchanged if the model returned
        nothing.
    """
    messages: list[BaseMessage] = [SystemMessage(rewrite_prompt())]
    for previous_question, previous_answer in history or []:
        messages += [HumanMessage(previous_question), AIMessage(previous_answer)]
    messages.append(HumanMessage(query))

    response: AIMessage = await get_chat_model().ainvoke(messages)
    normalized_query = str(response.content).strip()
    if not normalized_query:
        logger.info("normalize_query: empty reply, kept the original")
        return query

    logger.info(f"normalize_query: {query!r} -> {normalized_query!r}")
    return normalized_query
