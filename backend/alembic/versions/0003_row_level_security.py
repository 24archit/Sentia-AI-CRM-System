"""Close the tables to the public web API that Supabase puts on every database.

The app connects as the owner of the tables, which row level security does not limit.
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def _each(action: str):
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    names = bind.scalars(sa.text(
        "SELECT tablename FROM pg_tables WHERE schemaname = current_schema() AND tableowner = current_user"))  # fmt: skip
    for name in names.all():
        op.execute(f'ALTER TABLE "{name}" {action} ROW LEVEL SECURITY')


def upgrade():
    _each("ENABLE")


def downgrade():
    _each("DISABLE")
