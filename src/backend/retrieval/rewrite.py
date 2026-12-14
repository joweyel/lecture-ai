import logging

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langsmith import traceable

from retrieval.generate import get_chat_model
from retrieval.prompts import clarify_prompt, rewrite_prompt, title_prompt

logger = logging.getLogger(__name__)


@traceable
async def clarify_question(
    question: str,
    history: list[tuple[str, str]],
) -> str:
    """Restate a follow-up as a question that stands on its own.

    Runs only when a conversation has earlier questions, because there is
    nothing to resolve otherwise. The output is still a question, not a search
    query: `normalize_query` is what turns it into one.

    Parameters
    ----------
    question : str
        The question as the user typed it.
    history : list[tuple[str, str]]
        Earlier `(question, answer)` pairs of this conversation, oldest first.
        Without them there is no way to tell what "it" in a follow-up like
        "and how does it differ?" refers to.

    Returns
    -------
    str
        The restated question, or the question unchanged if the model returned
        nothing.
    """
    messages: list[BaseMessage] = [SystemMessage(clarify_prompt())]
    for previous_question, previous_answer in history:
        messages += [HumanMessage(previous_question), AIMessage(previous_answer)]
    messages.append(HumanMessage(question))

    response: AIMessage = await get_chat_model().ainvoke(messages)
    clarified = str(response.content).strip()
    if not clarified:
        logger.info("clarify_question: empty reply, kept the original")
        return question

    logger.info(f"clarify_question: {question!r} -> {clarified!r}")
    return clarified


@traceable
async def normalize_query(query: str) -> str:
    """Rewrite a question into a search query before it is embedded.

    Strips greetings, urgency and anything else the embedding should not see.
    Sees one question and no conversation, so a follow-up must be put through
    `clarify_question` first. The result goes to `search`, while `generate`
    still answers the question as it was asked.

    Parameters
    ----------
    query : str
        The question to convert, already standalone.

    Returns
    -------
    str
        The rewritten query, or the question unchanged if the model returned
        nothing.
    """
    response: AIMessage = await get_chat_model().ainvoke(
        [
            SystemMessage(rewrite_prompt()),
            HumanMessage(query),
        ]
    )
    normalized_query = str(response.content).strip()
    if not normalized_query:
        logger.info("normalize_query: empty reply, kept the original")
        return query

    logger.info(f"normalize_query: {query!r} -> {normalized_query!r}")
    return normalized_query


@traceable
async def generate_title(question: str) -> str:
    """Name a conversation from the question that started it.

    Runs once per conversation. The result is stored on `conversations` and
    shown in the sidebar, so it is read by a person and never by retrieval.

    Parameters
    ----------
    question : str
        The first question of the conversation.

    Returns
    -------
    str
        A short phrase, or the question's first 80 characters if the model
        returned nothing. Never empty: an unlabelled conversation cannot be
        renamed afterwards.
    """
    response: AIMessage = await get_chat_model().ainvoke(
        [
            SystemMessage(title_prompt()),
            HumanMessage(question),
        ]
    )
    title = str(response.content).strip()
    if not title:
        logger.info("generate_title: empty reply, fell back to the question")
        return question[:80]

    logger.info(f"generate_title: {question!r} -> {title!r}")
    return title
