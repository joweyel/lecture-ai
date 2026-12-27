from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, REAL
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base

type CitationDict = dict[str, Any]


class ChatAnswers(Base):
    """One answered question, with the settings that produced it.

    Every pipeline variant is a column rather than a separate table, so
    `docs/comparison.md` is one query over these rows.
    """

    __tablename__ = "chat_answers"
    __table_args__ = (
        CheckConstraint(
            "(input_tokens IS NULL OR input_tokens >= 0) "
            "AND (output_tokens IS NULL OR output_tokens >= 0)",
            name="chat_answers_tokens_nonnegative",
        ),
        CheckConstraint(
            "(top_k IS NULL OR top_k > 0) "
            "AND (candidates IS NULL OR candidates >= top_k)",
            name="chat_answers_retrieval_sizes",
        ),
        CheckConstraint(
            "temperature BETWEEN 0 AND 2",
            name="chat_answers_temperature_range",
        ),
        Index("chat_answers_user_created_idx", "user_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid, primary_key=True, server_default=func.gen_random_uuid()
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # groups the turns of one conversation, unused until session memory lands
    conversation_id: Mapped[UUID | None] = mapped_column(Uuid)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    # the question after the rewrite, which is what retrieval saw
    search_query: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    citations: Mapped[list[CitationDict]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    # every chunk given to the model, against which `citations` is a subset
    retrieved_chunk_ids: Mapped[list[UUID]] = mapped_column(
        ARRAY(Uuid), nullable=False, server_default=text("'{}'::uuid[]")
    )
    retrieval_mode: Mapped[str] = mapped_column(Text, nullable=False)
    agentic: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    model: Mapped[str] = mapped_column(Text, nullable=False)
    # The effective value, after the request's None falls back to the setting
    temperature: Mapped[float] = mapped_column(REAL, nullable=False, server_default="0")
    prompt_variant: Mapped[str] = mapped_column(Text, nullable=False)
    normalize_query: Mapped[bool] = mapped_column(Boolean, nullable=False)
    rerank: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # The effective sizes, after the request's None falls back to the default.
    # Nullable because the rows written before these columns existed cannot
    # say, not because a new row may leave them out
    top_k: Mapped[int | None] = mapped_column(Integer)
    candidates: Mapped[int | None] = mapped_column(Integer)
    # The agent's tool calls and their results, serialized. Null in every
    # other mode, where there is nothing between the question and the answer.
    # `none_as_null` so that None is SQL NULL: the default writes JSON null,
    # which `IS NULL` does not match and `jsonb_array_length` raises on
    steps: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB(none_as_null=True))
    # Null when the gate did not run. `none_as_null` as above
    gate: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # The answer call only. The gate's own tokens are inside `gate`
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    # Groups one eval batch, so `report.py` can leave out questions asked by
    # hand. Null is a question nobody tagged, which is every manual one
    run_tag: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self) -> str:
        return (
            f"<ChatAnswer {self.id} "
            f"mode={self.retrieval_mode} "
            f"model={self.model} "
            f"question={self.question[:10]}...>"
        )
