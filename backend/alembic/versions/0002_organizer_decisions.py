"""Persist organizer allocation decisions."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0002_organizer_decisions"
down_revision: Union[str, None] = "0001_registration_storage"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "organizer_decisions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tournament_id", sa.String(length=100), nullable=False),
        sa.Column("assignments", sa.JSON(), nullable=False),
        sa.Column("allocation", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tournament_id",
            name="uq_organizer_decision_tournament",
        ),
    )
    op.create_index(
        "ix_organizer_decisions_tournament_id",
        "organizer_decisions",
        ["tournament_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_organizer_decisions_tournament_id",
        table_name="organizer_decisions",
    )
    op.drop_table("organizer_decisions")
