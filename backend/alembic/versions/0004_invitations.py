"""Persist judge invitation statuses."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0004_invitations"
down_revision: Union[str, None] = "0003_local_registration_fields"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "invitations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tournament_id", sa.String(length=100), nullable=False),
        sa.Column("slot_id", sa.String(length=100), nullable=False),
        sa.Column("judge_id", sa.String(length=100), nullable=False),
        sa.Column("collegium", sa.String(length=30), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tournament_id",
            "slot_id",
            "judge_id",
            name="uq_invitation_tournament_slot_judge",
        ),
    )
    op.create_index(
        "ix_invitations_tournament_id",
        "invitations",
        ["tournament_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_invitations_tournament_id", table_name="invitations")
    op.drop_table("invitations")
