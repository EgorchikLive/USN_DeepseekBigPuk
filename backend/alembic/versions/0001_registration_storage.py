"""Create persistent tournament registrations."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0001_registration_storage"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "registrations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("competition_id", sa.String(length=100), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("phone", sa.String(length=50), nullable=True),
        sa.Column("full_name", sa.String(length=200), nullable=True),
        sa.Column("company", sa.String(length=200), nullable=True),
        sa.Column("experience_years", sa.String(length=50), nullable=True),
        sa.Column("current_role", sa.String(length=30), nullable=False),
        sa.Column("linked_participant_id", sa.String(length=100), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "competition_id",
            "email",
            name="uq_registration_competition_email",
        ),
    )
    op.create_index(
        "ix_registrations_competition_id",
        "registrations",
        ["competition_id"],
    )
    op.create_index("ix_registrations_email", "registrations", ["email"])


def downgrade() -> None:
    op.drop_index("ix_registrations_email", table_name="registrations")
    op.drop_index(
        "ix_registrations_competition_id",
        table_name="registrations",
    )
    op.drop_table("registrations")
