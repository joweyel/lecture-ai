import logging
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any
from uuid import UUID

from langchain.agents import create_agent
from langchain.agents.middleware import ToolCallLimitMiddleware
from langchain.tools import ToolRuntime
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    messages_to_dict,
)
from langchain_core.tools import tool
from langgraph.graph.state import CompiledStateGraph
from langsmith import traceable
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from retrieval.generate import build_context, get_chat_model, language_note
from retrieval.prompts import agent_prompt
from retrieval.rag import RetrievedChunk, SearchConfig, search
from schemas.chat import CitedAnswer

logger = logging.getLogger(__name__)


# Mutable, unlike the frozen dataclasses in `rag.py`, because the tool appends
# to `collected` and `queries` on every search and `run_agent` reads them
# afterwards. One request, one instance, so nothing else sees the mutation.
@dataclass
class AgentContext:
    """What the search tool needs, and what it records while running.

    Attributes
    ----------
    session : AsyncSession
        The request's database session.
    user_id : UUID
        Scoped on in every search. Never an argument the model can pass.
    cfg : SearchConfig
        `top_k`, `candidates` and `rerank` as the request set them.
    document_ids, edition_id, course_id, weeks
        The scope the user chose. The model cannot widen it.
    collected : list[RetrievedChunk]
        Every chunk handed to the model, in label order, across all searches.
        At most `cfg.top_k` times the number of searches.
    queries : list[str]
        What the model searched for, one entry per call. Not the user's
        question: these are the terms the model chose itself.
    """

    session: AsyncSession
    user_id: UUID
    cfg: SearchConfig
    document_ids: list[UUID] | None = None
    edition_id: UUID | None = None
    course_id: UUID | None = None
    weeks: list[int] | None = None
    collected: list[RetrievedChunk] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class AgentRun:
    """One agent run, in the shape the `chat_answers` row needs.

    Attributes
    ----------
    answer : str
        The answer text, and the only part that is rendered.
    citations : list[int]
        The `[S1]` numbers the answer used. Empty when the schema was
        rejected or nothing was cited.
    chunks : list[RetrievedChunk]
        Every chunk the model was given, in label order.
    queries : list[str]
        What it searched for. Empty when it answered without searching.
    input_tokens, output_tokens : int | None
        Summed over every model call, not read off the last one.
    model : str
        The model that produced the final message.
    steps : list[dict[str, Any]]
        The messages before the answer, serialized. The tool calls, their
        results and the artifacts, so a run can be read back without LangSmith.
    """

    answer: str
    citations: list[int]
    chunks: list[RetrievedChunk]
    queries: list[str]
    input_tokens: int | None
    output_tokens: int | None
    model: str
    steps: list[dict[str, Any]]


def as_artifact(chunks: list[RetrievedChunk]) -> list[dict[str, Any]]:
    """Reduce chunks to what survives a trip through JSONB.

    The ids are `UUID`, which the JSON encoder refuses, and `content` is
    already in the tool message beside the artifact, so neither belongs here.

    Parameters
    ----------
    chunks : list[RetrievedChunk]
        What one search returned.

    Returns
    -------
    list[dict[str, Any]]
        One dict per chunk: where it came from and how it scored.
    """
    return [
        {
            "chunk_id": str(chunk.chunk_id),
            "document_title": chunk.document_title,
            "chunk_index": chunk.chunk_index,
            "pages": chunk.pages,
            "score": chunk.score,
            "rerank_score": chunk.rerank_score,
        }
        for chunk in chunks
    ]


# This docstring is the tool description the model sees, in full, so it is
# written for the model rather than for a reader of this file
# `content_and_artifact` returns two things: the text the model reads, and the
# chunk objects, which ride along on the `ToolMessage` for the route to collect
@tool(response_format="content_and_artifact")
async def search_material(
    query: str, runtime: ToolRuntime[AgentContext]
) -> tuple[str, list[dict[str, Any]]]:
    """Search the user's own lecture material: slides, books, exercise sheets.

    Use this for any question about course content. One search is usually
    enough. If what comes back does not answer the question, search again with
    different wording, a synonym or the concept's fuller name, rather than
    repeating the same query.

    Parameters
    ----------
    query : str
        A short query naming the concept and its key terms. Not a sentence,
        and not the user's question copied out.
    runtime : ToolRuntime[AgentContext]
        Injected, and left out of the schema the model sees. Carries the
        session, the user id and the scope, so none of them is the model's
        to choose.

    Returns
    -------
    tuple[str, list[dict[str, Any]]]
        The matching passages, each labelled `[S1]`, `[S2]` and so on with its
        document title and page numbers. The labels continue across searches,
        so cite them exactly as they come back. A note instead when nothing
        matched. Where each passage came from rides along as the artifact,
        which the model never sees.
    """
    context: AgentContext = runtime.context

    chunks: list[RetrievedChunk] = await search(
        session=context.session,
        user_id=context.user_id,
        query=query,
        cfg=context.cfg,
        document_ids=context.document_ids,
        edition_id=context.edition_id,
        course_id=context.course_id,
        weeks=context.weeks,
    )

    context.queries.append(query)

    # A chunk an earlier search returned keeps its first label instead of
    # being sent again under a second one
    seen: set[UUID] = {chunk.chunk_id for chunk in context.collected}
    fresh: list[RetrievedChunk] = [c for c in chunks if c.chunk_id not in seen]

    # Labels continue where the last search stopped, so two searches cannot
    # both hand out `[S1]` and leave a citation pointing at the wrong page
    start: int = len(context.collected) + 1
    context.collected.extend(fresh)

    logger.info(
        f"search_material: {query!r} -> {len(fresh)} new of {len(chunks)} "
        f"from [S{start}]"
    )
    if not chunks:
        text: str = "Nothing found for that query."
    elif not fresh:
        text = "Nothing new. The sources you already have are the best matches."
    else:
        text = build_context(fresh, start=start)
    return text, as_artifact(fresh)


@lru_cache
def get_agent(
    model: str | None = None,
    temperature: float | None = None,
) -> CompiledStateGraph:
    """Build the agent, cached per model and temperature.

    Parameters
    ----------
    model : str | None
        Which chat model reasons and answers. None falls back to `CHAT_MODEL`.
    temperature : float | None
        How it samples. None falls back to `CHAT_TEMPERATURE`.

    Returns
    -------
    CompiledStateGraph
        The compiled graph `create_agent` returns. It holds nothing per
        request, so one instance serves them all; everything per request
        travels in the context.
    """
    return create_agent(
        model=get_chat_model(model, temperature),
        tools=[search_material],
        system_prompt=agent_prompt(),
        context_schema=AgentContext,
        # The prompt's three search cap, enforced rather than requested. Not
        # `exit_behavior="end"`: that jump is read before `structured_response`
        # is set, so the run would return without a `CitedAnswer`
        middleware=[
            ToolCallLimitMiddleware(
                tool_name="search_material", run_limit=3, exit_behavior="continue"
            )
        ],
        # Same schema as `generate`
        response_format=CitedAnswer,
    )


@traceable
async def run_agent(
    session: AsyncSession,
    user_id: UUID,
    question: str,
    cfg: SearchConfig,
    document_ids: list[UUID] | None = None,
    edition_id: UUID | None = None,
    course_id: UUID | None = None,
    weeks: list[int] | None = None,
    history: list[tuple[str, str]] | None = None,
    carried: list[RetrievedChunk] | None = None,
    model: str | None = None,
    temperature: float | None = None,
) -> AgentRun:
    """Answer a question by letting the model search as often as it needs.

    Parameters
    ----------
    session : AsyncSession
        The request's database session.
    user_id : UUID
        Scoped on in every search.
    question : str
        The question as it was typed. Unlike the other modes it is not
        rewritten first: choosing what to search for is the model's job here.
    cfg : SearchConfig
        Used as given by every search the model makes, `mode` included.
    document_ids, edition_id, course_id, weeks
        The scope the user chose.
    history : list[tuple[str, str]] | None
        Earlier question and answer pairs, oldest first.
    carried : list[RetrievedChunk] | None
        Chunks earlier turns cited, shown to the model as sources it already
        holds. They occupy `[S1]` onward, so a new search labels after them.
    model : str | None
        Which chat model to use. None falls back to `CHAT_MODEL`.
    temperature : float | None
        How it samples. None falls back to `CHAT_TEMPERATURE`.

    Returns
    -------
    AgentRun
        The answer and everything the `chat_answers` row needs.
    """
    context = AgentContext(
        session=session,
        user_id=user_id,
        cfg=cfg,
        document_ids=document_ids,
        edition_id=edition_id,
        course_id=course_id,
        weeks=weeks,
        # Seeded, so the first search labels from `[S{len(carried) + 1}]` and
        # a carried chunk found again keeps the number it already has
        collected=list(carried or []),
    )

    messages: list[BaseMessage] = []
    for previous_question, previous_answer in history or []:
        messages += [HumanMessage(previous_question), AIMessage(previous_answer)]
    if carried:
        # Without this the model sees its own earlier answers citing `[S1]`,
        # believes it still holds those sources, and answers from the prose
        messages.append(
            HumanMessage(
                "Sources you already have from earlier in this conversation. "
                "Cite them as they are numbered here, and search only for "
                f"what they do not cover.\n\n{build_context(carried)}"
            )
        )
    # The note is part of the state, so it is in front of the model on every
    # call of the run and not only the first one
    messages.append(HumanMessage(question + language_note(question)))

    result = await get_agent(model, temperature).ainvoke(
        {"messages": messages}, context=context
    )
    produced: list[BaseMessage] = result["messages"]

    # Summed, not read off the last message: a run that searched twice made
    # three model calls, and only the last one's usage would otherwise count
    input_tokens: int = 0
    output_tokens: int = 0
    for message in produced:
        usage = getattr(message, "usage_metadata", None)
        if usage:
            input_tokens += usage.get("input_tokens", 0)
            output_tokens += usage.get("output_tokens", 0)

    # The loop ends when the model answers without asking for a tool, so the
    # last message is the answer and everything before it is working notes
    final: BaseMessage = produced[-1]
    # None when the reply did not fit the schema
    structured: CitedAnswer | None = result.get("structured_response")
    if structured is None:
        logger.warning("run_agent: no structured response, using the raw text")
    logger.info(
        f"run_agent: {len(context.queries)} searches, "
        f"{len(context.collected)} chunks, {input_tokens + output_tokens} tokens"
    )
    return AgentRun(
        answer=structured.answer if structured else str(final.content),
        citations=structured.citations if structured else [],
        chunks=context.collected,
        queries=context.queries,
        input_tokens=input_tokens or None,
        output_tokens=output_tokens or None,
        model=final.response_metadata.get("model_name", model or settings.CHAT_MODEL),
        # From `len(messages)`: everything before it is the replayed history,
        # already stored by the turn that produced it
        steps=messages_to_dict(produced[len(messages) : -1]),
    )
