from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from models.enums import SourceType


class Sufficiency(BaseModel):
    """Whether the sources support an answer. Not the answer itself.

    Handed to `with_structured_output`, so the verdict is a schema the model
    fills rather than a sentence it may hedge. The docstring and the field
    descriptions are sent to the model, so they are written for it to read.
    """

    # First, because the fields are generated in order: a reason written after
    # the verdict would defend it rather than lead to it
    reason: str = Field(
        description=(
            "One sentence naming what the sources do or do not establish. "
            "Name the source numbers you are judging"
        )
    )
    sufficient: bool = Field(
        description=(
            "True when at least one source states or directly supports part of "
            "what the question asks. False when none of them does"
        )
    )


class CitedAnswer(BaseModel):
    """The shape the model must return: the answer, and which sources it used.

    Handed to `with_structured_output`, so naming the sources is a schema the
    model satisfies rather than an instruction it may ignore. The docstring and
    every field description are sent to the model as the schema's own
    documentation, so they are written for it to read.

    `citations` holds the numbers from the `[S1]` labels, not chunk ids. A
    number is something the model copies correctly; a UUID is not.
    """

    # First, because the fields are generated in order: reasoning written
    # after the answer would be a justification of it rather than a route to it
    reasoning: str | None = Field(
        None,
        description=(
            "Only when the instructions ask you to work through the sources "
            "before answering: what each source contributes to the question. "
            "Leave this out otherwise"
        ),
    )
    answer: str = Field(
        description=(
            "The answer to the question, based only on the given sources. Cite "
            "the sources inline as [S1], [S2] at the point they are used, so a "
            "reader can tell which sentence rests on which source"
        )
    )
    citations: list[int] = Field(
        description=(
            "The numbers of the sources cited in the answer, the same ones that "
            "appear as [S1] labels in the text"
        )
    )


class RetrievalParams(BaseModel):
    """The fields that decide which chunks a question retrieves.

    `/search` and `/chat` both inherit these, so a field added here appears
    on both. Fields that only change the answer belong on `ChatRequest`.
    """

    question: str = Field(min_length=1, max_length=2000, description="The question")
    retrieval_mode: Literal["none", "dense", "keyword", "hybrid"] = Field(
        "dense",
        description="How a search ranks. `none` skips retrieval and is the baseline",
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
    weeks: list[int] | None = Field(
        None,
        description=(
            "Restrict retrieval to these weeks. A week number only means "
            "something within an edition, so on its own this matches that "
            "week of every edition. Send `course_id` or `edition_id` to "
            "narrow it"
        ),
    )


class SearchRequest(RetrievalParams):
    """What a client sends to retrieve chunks without generating an answer.

    Used by the eval's retrieval runs, which need the ranked chunks and not
    an answer.
    """

    source_types: list[SourceType] | None = Field(
        None,
        description=(
            "Restrict retrieval to these kinds of material. None searches every kind"
        ),
    )


class ChatRequest(RetrievalParams):
    """What a client sends to ask a question.

    Every variant of the pipeline is a field here rather than a separate
    endpoint, so the same question can be run under different settings and
    the results compared from the stored rows. The retrieval fields are on
    `RetrievalParams`.
    """

    conversation_id: UUID | None = Field(
        None,
        description=(
            "The conversation this turn belongs to, as returned by a previous "
            "answer. None starts a new one"
        ),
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
    gate: bool = Field(
        True,
        description=(
            "Check whether the retrieved chunks support an answer, and refuse "
            "instead of answering when they do not. The eval turns this off "
            "for its ungated baseline"
        ),
    )
    run_tag: str | None = Field(
        None,
        max_length=100,
        description="Labels this row as part of one eval batch, so the "
        "comparison table can be grouped by it and questions asked by hand "
        "left out. None for a normal question",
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


class ConversationUpdate(BaseModel):
    """A new title for a conversation.

    The title is generated from the first question, which is a summary of what
    was asked rather than of what the conversation became. Renaming lets the
    list say what it is actually about.
    """

    title: str = Field(
        min_length=1,
        max_length=200,
        description="The new title. Leading and trailing spaces are stripped",
    )

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        """Reject a title that is only whitespace, rather than storing it.

        Parameters
        ----------
        value : str
            The title as sent.

        Returns
        -------
        str
            The title without surrounding whitespace.

        Raises
        ------
        ValueError
            If nothing is left once the whitespace is removed.
        """
        stripped = value.strip()
        if not stripped:
            raise ValueError("The title cannot be blank")
        return stripped


class ConversationSource(BaseModel):
    """One chunk an answer was given, read back from its stored id.

    Thinner than what `/chat` returns: the scores belonged to the search that
    ran then and are not stored per chunk, so they cannot be shown again.
    """

    model_config = ConfigDict(
        from_attributes=True,
    )

    chunk_id: UUID = Field(description="Which chunk this was")
    document_id: UUID = Field(
        description="The document it came from, to open the file it cites"
    )
    document_title: str = Field(description="That document's title")
    chunk_index: int = Field(description="Its position in that document")
    pages: list[int] = Field(
        description="The pages it covers, or its first and last line"
    )
    locator: Literal["page", "line"] = Field(
        "page", description="What the numbers in `pages` count"
    )
    content: str = Field(description="The chunk text, as the model saw it")


class SearchSource(ConversationSource):
    """One chunk behind an answer, with how it got there.

    The ranks say which half of a hybrid search found it: a chunk with only
    `text_rank` was missed by dense search entirely, which is the case BM25
    exists for. A `carried` chunk has neither rank, because no search this
    turn produced it.
    """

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
    carried: bool = Field(
        False, description="Cited by an earlier turn, not searched for again"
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
    citations: list[UUID] = Field(
        description="The `chunk_id`s the answer rests on, a subset of `sources`"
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
        description="What the search returned, in the order the labels used. "
        "A chunk deleted since, by a re-ingest, drops out"
    )
    citations: list[UUID] = Field(
        description="The `chunk_id`s the answer rests on, a subset of `sources`"
    )
