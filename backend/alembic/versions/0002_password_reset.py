"""One-time links to choose a new password."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("invites") as batch:
        batch.add_column(sa.Column("user_id", sa.String(32), nullable=True))
        batch.create_foreign_key("fk_invites_user_id_users", "users", ["user_id"], ["id"], ondelete="CASCADE")


def downgrade():
    # Reset links would turn into ordinary invitations.
    op.execute("DELETE FROM invites WHERE user_id IS NOT NULL")
    with op.batch_alter_table("invites") as batch:
        batch.drop_constraint("fk_invites_user_id_users", type_="foreignkey")
        batch.drop_column("user_id")
