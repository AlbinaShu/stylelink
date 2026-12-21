"""Persist immutable office plan identity and technical guard outcomes (opt-in)."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "af01320261221"
down_revision = "f310d6a928bc"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("generations", sa.Column("office_contract", postgresql.JSONB(), nullable=True))


def downgrade():
    op.drop_column("generations", "office_contract")
