from pathlib import Path

from alembic import op

from turnix.migrations import apply_revision

revision = '5a2ce684e33f561772d99d085319ee2e'
down_revision = '948c23b3e0885d1473bac31ac2bfb3a2'


def upgrade() -> None:
    archive = Path(__file__).resolve().parent.parent
    apply_revision(op.get_bind(), archive, revision, down_revision, '5a2ce684e33f561772d99d085319ee2e1076ae05866404fcfb9921df9e7117bd')


def downgrade() -> None:
    raise RuntimeError("Restore the database from a backup to roll back tariff history.")
