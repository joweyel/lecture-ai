import logging
from time import perf_counter
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from langchain_core.messages import AIMessage
from langchain_core.messages.ai import UsageMetadata
from langsmith import traceable
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.dependencies import CurrentUserId
from config import settings
from db.session import SessionDep
from models.chat import ChatAnswers, CitationDict
from models.chunk import Chunks
from models.conversation import Conversations
from models.document import Documents
from retrieval.agent import AgentRun, run_agent
from retrieval.generate import (
    GateRun,
    generate,
    is_sufficient,
    refusal,
    repair_escapes,
)
from retrieval.prompts import variants
from retrieval.rag import (
    RetrievalMode,
    RetrievedChunk,
    SearchConfig,
    chunks_by_id,
    config_for,
    locator_of,
    search,
)
from retrieval.rewrite import clarify_question, generate_title, normalize_query
from schemas.chat import (
    ChatRequest,
    ChatResponse,
    CitedAnswer,
    ConversationInfo,
    ConversationSource,
    ConversationTurn,
    ConversationUpdate,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])


async def get_or_create_conversation(
    session: AsyncSession,
    user_id: UUID,
    conversation_id: UUID | None,
    question: str,
) -> UUID:
    """Start a conversation, or confirm the caller owns the one they named.

    Parameters
    ----------
    session: AsyncSession
        The database session.
    user_id: UUID
        The ID of the current user.
    conversation_id: UUID | None
        The conversation to continue. None starts a new one.
    question: str
        The question being asked. A new conversation is titled from it, and an
        existing one ignores it.

    Returns
    -------
    UUID
        The conversation this answer belongs to.

    Raises
    ------
    HTTPException
        404 if the conversation does not exist or belongs to somebody else.
        One status for both, so the response does not say which.
    """
    if conversation_id is None:
        conversation = Conversations(
            user_id=user_id,
            title=await generate_title(question),
        )
        session.add(conversation)
        # The id comes from the server default, so it has to be fetched before
        # the answer row can reference it.
        await session.flush()
        return conversation.id

    owned: UUID | None = await session.scalar(
        select(Conversations.id).where(
            Conversations.id == conversation_id,
            Conversations.user_id == user_id,
        )
    )
    if owned is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No such conversation",
        )
    return owned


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


@traceable
async def conversation_sources(
    session: AsyncSession,
    conversation_id: UUID,
    user_id: UUID,
    turns: int | None = None,
) -> list[RetrievedChunk]:
    """Fetch the chunks the most recent answers cited.

    A follow-up that says `[S1]` means a source from earlier in the
    conversation. Handing those chunks to the next turn is what lets the
    model cite them without searching for them again.

    `citations` is read rather than `retrieved_chunk_ids`: a turn retrieves
    around ten chunks and cites two or three, and only the cited ones are
    worth the context.

    Parameters
    ----------
    session: AsyncSession
        The database session.
    conversation_id: UUID
        Which conversation to read.
    user_id: UUID
        Whose conversation it must be, as in `conversation_history`.
    turns: int | None
        How many recent turns contribute. None uses `HISTORY_TOOL_TURNS`.

    Returns
    -------
    list[RetrievedChunk]
        Marked `carried`, oldest citation first, each chunk once. Empty on
        the first question of a conversation.
    """
    rows = await session.execute(
        select(ChatAnswers.citations)
        .where(
            ChatAnswers.conversation_id == conversation_id,
            ChatAnswers.user_id == user_id,
        )
        .order_by(ChatAnswers.created_at.desc())
        .limit(settings.HISTORY_TOOL_TURNS if turns is None else turns)
    )

    # Oldest turn first, so a chunk cited twice keeps its earliest position
    chunk_ids: list[UUID] = []
    for (citations,) in reversed(rows.all()):
        for citation in citations or []:
            chunk_id = UUID(citation["chunk_id"])
            if chunk_id not in chunk_ids:
                chunk_ids.append(chunk_id)

    return await chunks_by_id(session, user_id, chunk_ids)


@router.post("", response_model=ChatResponse)
@traceable
async def ask(
    session: SessionDep,
    user_id: CurrentUserId,
    chat_request: ChatRequest,
) -> dict[str, Any]:
    """Answer a question from the user's own material.

    Either the agent searches for itself, or one search feeds one prompt. With
    `gate` the chunks are judged before the answer is written, and a question
    they do not support is refused instead. Every answer is stored in
    `chat_answers` with the settings that produced it, so the eval reads rows
    rather than re-running the pipeline.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user.
    chat_request: ChatRequest
        The question, plus every optional lever: `conversation_id`,
        `retrieval_mode`, `agentic`, `rerank`, `gate`, `model`, `temperature`,
        `prompt_variant`, `normalize_query`, `top_k`, `candidates`, `run_tag`
        and the scope as `document_ids`, `edition_id` or `course_id`.

    Returns
    -------
    dict[str, Any]
        The stored row's `id`, the `conversation_id` it belongs to, the answer,
        the sources it was given in `[S1]` order, the `citations` among them
        the answer rests on, and the settings that produced it:
        `retrieval_mode`, `agentic`, `model`, `temperature`, `prompt_variant`,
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
    if chat_request.agentic and chat_request.retrieval_mode == "none":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="agentic needs something to search: retrieval_mode cannot be none",
        )

    cfg: SearchConfig = config_for(
        top_k=chat_request.top_k,
        candidates=chat_request.candidates,
        mode=chat_request.retrieval_mode,
        rerank=chat_request.rerank,
    )
    # Titling a new conversation is one model call, kept outside the timer below
    # so `latency_ms` stays comparable between a first question and a follow-up.
    conversation_id: UUID = await get_or_create_conversation(
        session=session,
        user_id=user_id,
        conversation_id=chat_request.conversation_id,
        question=chat_request.question,
    )

    # measures the whole pipeline, so it is comparable across retrieval modes
    started: float = perf_counter()

    # Read before the clarification, which needs it to resolve "it" and "das"
    # into whatever the previous answer was about.
    history: list[tuple[str, str]] = await conversation_history(
        session=session,
        conversation_id=conversation_id,
        user_id=user_id,
    )

    query: str = chat_request.question
    # Resolved here, not in `get_chat_model`, so the row stores the value that
    # was used rather than the None that asked for the default
    temperature: float = (
        settings.CHAT_TEMPERATURE
        if chat_request.temperature is None
        else chat_request.temperature
    )
    # Only the agent has anything between the question and the answer
    steps: list[dict[str, Any]] | None = None
    # The `[S1]` numbers the model used. Empty when the schema was rejected
    cited: list[int] = []
    # None stays when the gate refuses before `generate` runs: no answer call
    # was made, so there is nothing to count
    input_tokens: int | None = None
    output_tokens: int | None = None
    # What the gate decided, null when it did not run
    gate: dict[str, Any] | None = None
    # What the request asked for, which the agentic branch overrides below
    prompt_variant: str = chat_request.prompt_variant
    normalized: bool = chat_request.normalize_query

    if chat_request.agentic:
        # The agent has its own prompt and picks its own search terms
        prompt_variant = "agent"
        normalized = False
        # The one-shot path always searches, so only the agent can answer a
        # follow-up without retrieving and needs the earlier sources back
        carried: list[RetrievedChunk] = await conversation_sources(
            session=session,
            conversation_id=conversation_id,
            user_id=user_id,
        )
        run: AgentRun = await run_agent(
            session=session,
            user_id=user_id,
            question=chat_request.question,
            cfg=cfg,
            document_ids=chat_request.document_ids,
            edition_id=chat_request.edition_id,
            course_id=chat_request.course_id,
            weeks=chat_request.weeks,
            history=history,
            carried=carried,
            model=chat_request.model,
            temperature=temperature,
        )
        steps = run.steps
        # `search_query` is NOT NULL, and a greeting is answered without
        # searching at all, so the question stands in for the missing queries
        query = "; ".join(run.queries) or chat_request.question
        answer = run.answer
        cited = run.citations
        chunks = run.chunks
        model = run.model
        input_tokens = run.input_tokens
        output_tokens = run.output_tokens
        # After the fact, because the agent answers inside its own loop. The
        # citations go with the answer they belonged to
        if chat_request.gate:
            gate_run: GateRun = await is_sufficient(
                chat_request.question,
                chunks,
                chat_request.model,
                temperature,
                history=history,
            )
            gate = gate_run.as_row()
            if not gate_run.verdict.sufficient:
                answer = refusal(chat_request.question)
                cited = []

    else:
        if history:
            query = await clarify_question(query, history)
        if chat_request.normalize_query:
            query = await normalize_query(query)

        chunks = await search(
            session=session,
            user_id=user_id,
            query=query,
            cfg=cfg,
            document_ids=chat_request.document_ids,
            edition_id=chat_request.edition_id,
            course_id=chat_request.course_id,
            weeks=chat_request.weeks,
        )
        # Before `generate`, so a refused question pays for one call, not two
        gated: bool = False
        if chat_request.gate:
            gate_run = await is_sufficient(
                chat_request.question,
                chunks,
                chat_request.model,
                temperature,
                history=history,
            )
            gate = gate_run.as_row()
            gated = not gate_run.verdict.sufficient

        if gated:
            answer = refusal(chat_request.question)
            model = chat_request.model or settings.CHAT_MODEL
        else:
            result: dict[str, Any] = await generate(
                chat_request.question,
                chunks,
                chat_request.prompt_variant,
                chat_request.model,
                temperature,
                history=history,
            )
            response: AIMessage = result["raw"]
            parsed: CitedAnswer | None = result["parsed"]
            if parsed is None:
                # Schema rejected. The text is still in the raw message
                logger.warning(f"ask: schema rejected, {result['parsing_error']}")
                answer = str(response.content)
            else:
                answer = parsed.answer
                cited = parsed.citations
            # normalized across providers, unlike `response_metadata["token_usage"]`
            usage: UsageMetadata | dict[str, int] = response.usage_metadata or {}
            input_tokens = usage.get("input_tokens")
            output_tokens = usage.get("output_tokens")
            # what answered, not what was asked for: `gpt-4o-mini-2024-07-18`
            model = response.response_metadata.get(
                "model_name", chat_request.model or settings.CHAT_MODEL
            )

    latency_ms = int((perf_counter() - started) * 1000)
    # Both branches, and before the row is built, so what is stored is what
    # the model meant to write
    answer = repair_escapes(answer)
    # `search` returns early for RetrievalMode.NONE, so no rerank ran there
    reranked: bool = cfg.rerank and cfg.mode is not RetrievalMode.NONE

    # `[S1]` is a position in `chunks`, so it resolves here or nowhere. An out
    # of range number names a source that was never sent, and is dropped
    citations: list[CitationDict] = [
        {
            "chunk_id": str(chunks[number - 1].chunk_id),
            "pages": chunks[number - 1].pages,
        }
        for number in sorted(set(cited))
        if 1 <= number <= len(chunks)
    ]
    # Left in the answer text on purpose: stripping them would turn an
    # ungrounded answer into a confident uncited one
    dangling: list[int] = [n for n in sorted(set(cited)) if not 1 <= n <= len(chunks)]
    if dangling:
        logger.warning(f"ask: {dangling} cite nothing, {len(chunks)} sources given")

    row = ChatAnswers(
        user_id=user_id,
        conversation_id=conversation_id,
        question=chat_request.question,
        search_query=query,
        answer=answer,
        retrieval_mode=cfg.mode,
        agentic=chat_request.agentic,
        model=model,
        temperature=temperature,
        prompt_variant=prompt_variant,
        normalize_query=normalized,
        rerank=reranked,
        # From `cfg`, not the request: the clamped values are what ran
        top_k=cfg.top_k,
        candidates=cfg.candidates,
        run_tag=chat_request.run_tag,
        retrieved_chunk_ids=[chunk.chunk_id for chunk in chunks],
        citations=citations,
        steps=steps,
        gate=gate,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        latency_ms=latency_ms,
    )
    session.add(row)
    await session.commit()

    return {
        "id": row.id,
        "conversation_id": conversation_id,
        "answer": answer,
        "retrieval_mode": cfg.mode,
        "agentic": chat_request.agentic,
        "model": model,
        "temperature": temperature,
        "prompt_variant": prompt_variant,
        "search_query": query,
        "top_k": cfg.top_k,
        "candidates": cfg.candidates,
        "sources": chunks,
        "citations": [citation["chunk_id"] for citation in citations],
    }


@router.get("/conversations")
async def list_conversations(
    session: SessionDep,
    user_id: CurrentUserId,
) -> list[ConversationInfo]:
    """List the caller's conversations, most recently used first.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user. Also the only scope: a conversation is
        never visible to anybody else.

    Returns
    -------
    list[ConversationInfo]
        One entry per conversation, newest activity first. Empty if the user
        has asked nothing yet.
    """
    rows = await session.execute(
        select(
            Conversations.id.label("conversation_id"),
            Conversations.title,
            func.count(ChatAnswers.id).label("questions"),
            func.max(ChatAnswers.created_at).label("updated_at"),
        )
        .join(ChatAnswers, ChatAnswers.conversation_id == Conversations.id)
        .where(Conversations.user_id == user_id)
        .group_by(Conversations.id)
        .order_by(func.max(ChatAnswers.created_at).desc())
    )
    return [ConversationInfo.model_validate(row) for row in rows.all()]


@router.get("/conversations/{conversation_id}")
async def read_conversation(
    session: SessionDep,
    user_id: CurrentUserId,
    conversation_id: UUID,
) -> list[ConversationTurn]:
    """Read one conversation's questions and answers, oldest first.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user. Scoped on, so a guessed id reads nothing.
    conversation_id: UUID
        Which conversation to read.

    Returns
    -------
    list[ConversationTurn]
        Every turn, oldest first, so a client can repaint the chat in order,
        each carrying the chunks its answer was given and which of them it
        cited.

    Raises
    ------
    HTTPException
        404 if the conversation does not exist or belongs to somebody else.
    """
    rows = await session.execute(
        select(
            ChatAnswers.question,
            ChatAnswers.answer,
            ChatAnswers.created_at,
            ChatAnswers.retrieved_chunk_ids,
            ChatAnswers.citations,
        )
        .where(
            ChatAnswers.conversation_id == conversation_id,
            ChatAnswers.user_id == user_id,
        )
        .order_by(ChatAnswers.created_at)
    )
    answers = rows.all()
    if not answers:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No such conversation",
        )

    # One query for the whole conversation, not one per turn
    wanted: set[UUID] = {
        chunk_id for answer in answers for chunk_id in answer.retrieved_chunk_ids
    }
    by_id: dict[UUID, ConversationSource] = {}
    if wanted:
        chunk_rows = await session.execute(
            select(
                Chunks.id,
                Chunks.document_id,
                Documents.title,
                Chunks.chunk_index,
                Chunks.content,
                Chunks.meta_data,
            )
            .join(Documents, Chunks.document_id == Documents.id)
            .where(Chunks.id.in_(wanted), Documents.user_id == user_id)
        )
        by_id = {
            row.id: ConversationSource(
                chunk_id=row.id,
                document_id=row.document_id,
                document_title=row.title,
                chunk_index=row.chunk_index,
                content=row.content,
                pages=list(row.meta_data.get("pages", [])),
                # Without this every stored source claims to be paginated,
                # and a markdown chunk opens in the PDF viewer
                locator=locator_of(row.meta_data),
            )
            for row in chunk_rows
        }

    return [
        ConversationTurn(
            question=answer.question,
            answer=answer.answer,
            created_at=answer.created_at,
            # Order is the labelling: `[S1]` is the first id stored. A chunk a
            # re-ingest replaced is simply absent
            sources=[
                by_id[chunk_id]
                for chunk_id in answer.retrieved_chunk_ids
                if chunk_id in by_id
            ],
            citations=[citation["chunk_id"] for citation in answer.citations],
        )
        for answer in answers
    ]


@router.patch(
    "/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def rename_conversation(
    session: SessionDep,
    user_id: CurrentUserId,
    conversation_id: UUID,
    update: ConversationUpdate,
) -> None:
    """Give one conversation a new title.

    Only the title can change. The answers in it, and the counts derived from
    them, are a record of what happened and are not editable.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user.
    conversation_id: UUID
        Which conversation to rename.
    update: ConversationUpdate
        The new title, already stripped and checked for being non-blank.

    Raises
    ------
    HTTPException
        404 if it does not exist or belongs to somebody else. One status for
        both, so the response does not say which.
    """
    conversation = await session.scalar(
        select(Conversations).where(
            Conversations.id == conversation_id,
            Conversations.user_id == user_id,
        )
    )
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No such conversation",
        )

    conversation.title = update.title
    await session.commit()


@router.delete(
    "/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_conversation(
    session: SessionDep,
    user_id: CurrentUserId,
    conversation_id: UUID,
) -> None:
    """Delete one conversation and every answer in it.

    The answers go with it through the foreign key's cascade, so their stored
    token counts and latency are gone too.

    Parameters
    ----------
    session: SessionDep
        The database session.
    user_id: CurrentUserId
        The ID of the current user.
    conversation_id: UUID
        Which conversation to delete.

    Raises
    ------
    HTTPException
        404 if it does not exist or belongs to somebody else. One status for
        both, so the response does not say which.
    """
    result = await session.execute(
        delete(Conversations).where(
            Conversations.id == conversation_id,
            Conversations.user_id == user_id,
        )
    )
    if result.rowcount == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No such conversation",
        )
    await session.commit()
