"""Queue and cache one Polza result per outfit."""

import sqlalchemy as sa
from alembic import op

revision = "f28ab051e3cd"
down_revision = "f24a9d8b713e"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "outfit_collages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("cache_key", sa.String(64), nullable=False, unique=True),
        sa.Column("references", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("run_at", sa.DateTime(timezone=True)),
        sa.Column("provider_id", sa.String(128)),
        sa.Column("image", sa.LargeBinary()),
    )
    op.create_index("ix_outfit_collages_run_at", "outfit_collages", ["run_at"])


def downgrade():
    op.drop_index("ix_outfit_collages_run_at", table_name="outfit_collages")
    op.drop_table("outfit_collages")
