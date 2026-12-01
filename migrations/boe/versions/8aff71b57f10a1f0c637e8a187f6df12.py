from pathlib import Path

from alembic import op

from turnix.migrations import apply_revision

revision = '8aff71b57f10a1f0c637e8a187f6df12'
down_revision = '6d183a3228fda0bc086e8c1f0d21e0f5'


def upgrade() -> None:
    archive = Path(__file__).resolve().parent.parent
    apply_revision(op.get_bind(), archive, revision, down_revision, '8aff71b57f10a1f0c637e8a187f6df120f8915c265457f1328365a8286467f1e')


def downgrade() -> None:
    raise RuntimeError("Restore the database from a backup to roll back tariff history.")
