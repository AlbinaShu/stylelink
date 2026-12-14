"""Add account-specific saved outfits.

Revision ID: d6c8a9b0e1f2
Revises: a2f0949652f5
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "d6c8a9b0e1f2"
down_revision = "a2f0949652f5"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "favorite_outfits",
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("outfit_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("outfits.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_favorite_outfits_outfit_id", "favorite_outfits", ["outfit_id"])


def downgrade():
    op.drop_index("ix_favorite_outfits_outfit_id", table_name="favorite_outfits")
    op.drop_table("favorite_outfits")
