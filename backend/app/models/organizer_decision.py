from datetime import datetime, timezone
import uuid

from sqlalchemy import DateTime, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class OrganizerDecision(Base):
    __tablename__ = "organizer_decisions"
    __table_args__ = (
        UniqueConstraint("tournament_id", name="uq_organizer_decision_tournament"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    tournament_id: Mapped[str] = mapped_column(String(100), index=True)
    assignments: Mapped[dict[str, dict[str, list[str]]]] = mapped_column(
        JSON,
        default=dict,
    )
    allocation: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="draft")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "tournament_id": self.tournament_id,
            "assignments": self.assignments,
            "allocation": self.allocation,
            "status": self.status,
            "updated_at": self.updated_at.isoformat(),
        }
