from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base


class Conversations(Base):
    """One conversation, holding what an answer row cannot.

    The questions and answers live in `chat_answers`. This table exists for the
    title, which is set once from the first question and would otherwise have
    to be recomputed from those rows on every request.
    """

    __tablename__ = "conversations"

    id: Mapped[UUID] = mapped_column(
        Uuid, primary_key=True, server_default=func.gen_random_uuid()
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # Set by `generate_title` from the first question, then editable through
    # PATCH /chat/conversations/{id}
    title: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    def __repr__(self) -> str:
        """Identify the row in logs and the debugger.

        Returns
        -------
        str
            The id and the title.
        """
        return f"<Conversations id={self.id} title={self.title!r}>"
