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
        "dense", description="`none` skips retrieval and is the baseline"
    )
    model: str | None = Field(
        None, description="Overrides the configured chat model for this request"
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


class Citation(BaseModel):
    """One page of one chunk, as support for part of an answer."""

    model_config = ConfigDict(
        from_attributes=True,
    )

    chunk_id: UUID = Field(description="The chunk the claim came from")
    page: int = Field(ge=1, description="Page in the source document")


class GeneratedAnswer(BaseModel):
    """The shape the model must return.

    Handed to `with_structured_output`, so citing becomes a schema the model
    has to satisfy instead of an instruction it may ignore.
    """

    answer: str = Field(description="The answer, in the language of the question")
    citations: list[Citation] = Field(
        default_factory=list, description="Sources supporting the answer"
    )


class ChatResponse(GeneratedAnswer):
    """What the API returns: the generated answer plus what produced it."""

    id: UUID = Field(description="The stored `chat_answers` row")
    retrieval_mode: str = Field(description="Which pipeline answered")
    model: str = Field(description="Which model wrote the answer")
    retrieved: int = Field(description="How many chunks the model was given")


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
