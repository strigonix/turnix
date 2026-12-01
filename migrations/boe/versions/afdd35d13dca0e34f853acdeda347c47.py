from pathlib import Path

from alembic import op

from turnix.migrations import apply_revision

revision = 'afdd35d13dca0e34f853acdeda347c47'
down_revision = '8aff71b57f10a1f0c637e8a187f6df12'


def upgrade() -> None:
    archive = Path(__file__).resolve().parent.parent
    apply_revision(op.get_bind(), archive, revision, down_revision, 'afdd35d13dca0e34f853acdeda347c4753c3fa9f47e47de7efb3f992c1ec422e')


def downgrade() -> None:
    raise RuntimeError("Restore the database from a backup to roll back tariff history.")
