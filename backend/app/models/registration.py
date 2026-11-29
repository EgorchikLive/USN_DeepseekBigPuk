from datetime import datetime, timezone
import uuid

from sqlalchemy import DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class UserRegistration(Base):
    __tablename__ = "registrations"
    __table_args__ = (
        UniqueConstraint(
            "competition_id",
            "email",
            name="uq_registration_competition_email",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    competition_id: Mapped[str] = mapped_column(String(100), index=True)
    email: Mapped[str] = mapped_column(String(320), index=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    full_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    company: Mapped[str | None] = mapped_column(String(200), nullable=True)
    experience_years: Mapped[str | None] = mapped_column(String(50), nullable=True)
    current_role: Mapped[str] = mapped_column(String(30), default="Player")
    linked_participant_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="pending")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    def to_dict(self) -> dict[str, str | None]:
        return {
            "id": self.id,
            "competition_id": self.competition_id,
            "email": self.email,
            "phone": self.phone,
            "full_name": self.full_name,
            "company": self.company,
            "experience_years": self.experience_years,
            "current_role": self.current_role,
            "linked_participant_id": self.linked_participant_id,
            "status": self.status,
            "updated_at": self.updated_at.isoformat(),
        }
