from alembic import op

from turnix.fiscal_storage import metadata

revision = "0004_fiscal_ingestion"
down_revision = "0003_historical_fiscal_rules"


def upgrade() -> None:
    metadata.create_all(op.get_bind())


def downgrade() -> None:
    raise RuntimeError("Restore a database backup to roll back fiscal ingestion.")
