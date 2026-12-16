from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    """What a client sends to ask a question.

    Every variant of the pipeline is a field here rather than a separate
    endpoint, so the same question can be run under different settings and
    the results compared from the stored rows.
    """

    question: str = Field(min_length=1, max_length=2000, description="The question")
    conversation_id: UUID | None = Field(
        None,
        description=(
            "The conversation this turn belongs to, as returned by a previous "
            "answer. None starts a new one"
        ),
    )
    retrieval_mode: Literal["none", "dense", "keyword", "hybrid"] = Field(
        "dense",
        description="How a search ranks. `none` skips retrieval and is the baseline",
    )
    agentic: bool = Field(
        False,
        description="Let the model decide whether and how often to search, "
        "using `retrieval_mode` for each search it makes",
    )
    model: str | None = Field(
        None, description="Overrides the configured chat model for this request"
    )
    temperature: float | None = Field(
        None,
        ge=0.0,
        le=2.0,
        description="Overrides `CHAT_TEMPERATURE` for this request",
    )
    prompt_variant: str = Field(
        "permissive", description="Which answer prompt to use, see `PROMPTS_FILE`"
    )
    normalize_query: bool = Field(
        True, description="Rewrite the question into a search query before embedding"
    )
    top_k: int | None = Field(
        None, ge=1, le=50, description="How many chunks to give the model"
    )
    candidates: int | None = Field(
        None, ge=1, le=200, description="How many rows the search ranks before top_k"
    )
    rerank: bool = Field(
        False, description="Rescore the candidates with a cross encoder before top_k"
    )
    document_ids: list[UUID] | None = Field(
        None, description="Restrict retrieval to these documents. None searches all"
    )
    edition_id: UUID | None = Field(
        None, description="Restrict retrieval to one lecture edition's material"
    )
    course_id: UUID | None = Field(
        None, description="Restrict retrieval to every edition of one course"
    )


class ConversationInfo(BaseModel):
    """One conversation, as the sidebar lists it.

    The title is read from `conversations`. The question count and the
    timestamp are counted from `chat_answers`, because both change with every
    question while the title never does.
    """

    model_config = ConfigDict(
        from_attributes=True,
    )

    conversation_id: UUID = Field(description="Send this back to continue it")
    title: str = Field(description="A short phrase naming what it is about")
    updated_at: datetime = Field(description="When its newest answer was stored")
    questions: int = Field(ge=1, description="How many questions it holds")


class ConversationSource(BaseModel):
    """One chunk an answer was given, read back from its stored id.

    Thinner than what `/chat` returns: the scores belonged to the search that
    ran then and are not stored per chunk, so they cannot be shown again.
    """

    model_config = ConfigDict(
        from_attributes=True,
    )

    chunk_id: UUID = Field(description="Which chunk this was")
    document_title: str = Field(description="The document it came from")
    chunk_index: int = Field(description="Its position in that document")
    pages: list[int] = Field(description="The pages it covers")
    content: str = Field(description="The chunk text, as the model saw it")


class SearchSource(ConversationSource):
    """One chunk a fresh search returned, with how it got there.

    The ranks say which half of a hybrid search found it: a chunk with only
    `text_rank` was missed by dense search entirely, which is the case BM25
    exists for.
    """

    document_id: UUID = Field(description="The document it came from")
    score: float = Field(
        description="The ranking score, per mode and not comparable across them"
    )
    vector_rank: int | None = Field(
        None, description="Its position in the dense results"
    )
    text_rank: int | None = Field(None, description="Its position in the BM25 results")
    rerank_score: float | None = Field(
        None, description="The cross encoder's score, null without rerank"
    )


class ChatResponse(BaseModel):
    """What `POST /chat` returns: the answer, and what produced it.

    The settings come back because the caller may not have set them: the
    defaults live on the server, and the eval reads them off the response
    rather than assuming what it asked for.
    """

    id: UUID = Field(description="The stored `chat_answers` row")
    conversation_id: UUID = Field(description="Send this back to continue the thread")
    answer: str = Field(description="The answer, in the language of the question")
    retrieval_mode: str = Field(description="How each search ranked")
    agentic: bool = Field(description="Whether the model drove the searching")
    model: str = Field(description="Which model wrote the answer")
    temperature: float = Field(description="The temperature the answer was written at")
    prompt_variant: str = Field(
        description="Which system prompt was used. `agent` in agentic mode, "
        "which is not a value a request may set"
    )
    search_query: str = Field(
        description="What was searched for, after any rewrite. The agent's "
        "queries joined with a semicolon"
    )
    top_k: int = Field(description="How many sources the model was given")
    candidates: int = Field(description="How many were retrieved before `top_k`")
    sources: list[SearchSource] = Field(
        description="The sources, in the order their `[S1]` labels used"
    )


class ConversationTurn(BaseModel):
    """One question and the answer it got, for repainting a conversation."""

    model_config = ConfigDict(
        from_attributes=True,
    )

    question: str = Field(description="What was asked, before any rewrite")
    answer: str = Field(description="What the model replied")
    created_at: datetime = Field(description="When the answer was stored")
    sources: list[ConversationSource] = Field(
        description="What the answer cites, in the order the labels used. "
        "A chunk deleted since, by a re-ingest, drops out"
    )
