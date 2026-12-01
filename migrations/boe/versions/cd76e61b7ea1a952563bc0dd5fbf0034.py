from pathlib import Path

from alembic import op

from turnix.migrations import apply_revision

revision = 'cd76e61b7ea1a952563bc0dd5fbf0034'
down_revision = 'f1a2d80e25511c9038479062cbe3aa51'


def upgrade() -> None:
    archive = Path(__file__).resolve().parent.parent
    apply_revision(op.get_bind(), archive, revision, down_revision, 'cd76e61b7ea1a952563bc0dd5fbf0034f55e84e9ae7f240e80332bd012e4dabe')


def downgrade() -> None:
    raise RuntimeError("Restore the database from a backup to roll back tariff history.")
