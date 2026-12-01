from pathlib import Path

from alembic import op

from turnix.migrations import apply_revision

revision = 'f1a2d80e25511c9038479062cbe3aa51'
down_revision = '88d1f222187df5bf0f505da6b7486294'


def upgrade() -> None:
    archive = Path(__file__).resolve().parent.parent
    apply_revision(op.get_bind(), archive, revision, down_revision, 'f1a2d80e25511c9038479062cbe3aa51b284982257a96acaf3048aafb677205e')


def downgrade() -> None:
    raise RuntimeError("Restore the database from a backup to roll back tariff history.")
