"""Create the durable v2 staging schema."""

from alembic import op

from app.pipeline_v2.orm import Base

revision = "20260722_01"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create all initial staging tables from the reviewed metadata contract."""

    Base.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    """Remove all v2 staging tables."""

    Base.metadata.drop_all(bind=op.get_bind())
