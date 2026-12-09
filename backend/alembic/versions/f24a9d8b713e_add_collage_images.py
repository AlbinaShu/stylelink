"""Persist Polza photo edits and the queue shared by collage views."""

import sqlalchemy as sa
from alembic import op

revision = "f24a9d8b713e"
down_revision = "d6c8a9b0e1f2"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "collage_images",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("cache_key", sa.String(64), nullable=False, unique=True),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("category", sa.String(50), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("run_at", sa.DateTime(timezone=True)),
        sa.Column("provider_id", sa.String(128)),
        sa.Column("image", sa.LargeBinary()),
    )
    op.create_index("ix_collage_images_run_at", "collage_images", ["run_at"])


def downgrade():
    op.drop_index("ix_collage_images_run_at", table_name="collage_images")
    op.drop_table("collage_images")
