"""Keep actionable generation failure reasons."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "f310d6a928bc"
down_revision = "f28ab051e3cd"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("generations", sa.Column("error_code", sa.String(80), nullable=True))
    op.add_column("generations", sa.Column("error_details", postgresql.JSONB(), nullable=True))


def downgrade():
    op.drop_column("generations", "error_details")
    op.drop_column("generations", "error_code")
