"""Store profile and availability data for local fallback registrations."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0003_local_registration_fields"
down_revision: Union[str, None] = "0002_organizer_decisions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "registrations",
        sa.Column("club", sa.String(length=200), nullable=True),
    )
    op.add_column(
        "registrations",
        sa.Column("position", sa.String(length=200), nullable=True),
    )
    op.add_column(
        "registrations",
        sa.Column("country", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "registrations",
        sa.Column("city", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "registrations",
        sa.Column(
            "combined",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "registrations",
        sa.Column(
            "time_slot_ids",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
    )


def downgrade() -> None:
    op.drop_column("registrations", "time_slot_ids")
    op.drop_column("registrations", "combined")
    op.drop_column("registrations", "city")
    op.drop_column("registrations", "country")
    op.drop_column("registrations", "position")
    op.drop_column("registrations", "club")
