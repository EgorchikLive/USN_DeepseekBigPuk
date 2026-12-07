from datetime import datetime, timezone
import uuid

from sqlalchemy import DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Invitation(Base):
    __tablename__ = "invitations"
    __table_args__ = (
        UniqueConstraint(
            "tournament_id",
            "slot_id",
            "judge_id",
            name="uq_invitation_tournament_slot_judge",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    tournament_id: Mapped[str] = mapped_column(String(100), index=True)
    slot_id: Mapped[str] = mapped_column(String(100))
    judge_id: Mapped[str] = mapped_column(String(100))
    collegium: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default="proposed")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "tournament_id": self.tournament_id,
            "slot_id": self.slot_id,
            "judge_id": self.judge_id,
            "collegium": self.collegium,
            "status": self.status,
            "updated_at": self.updated_at.isoformat(),
        }
