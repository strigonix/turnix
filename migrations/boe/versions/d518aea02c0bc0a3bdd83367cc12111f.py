from pathlib import Path

from alembic import op

from turnix.migrations import apply_revision

revision = 'd518aea02c0bc0a3bdd83367cc12111f'
down_revision = '5a2ce684e33f561772d99d085319ee2e'


def upgrade() -> None:
    archive = Path(__file__).resolve().parent.parent
    apply_revision(op.get_bind(), archive, revision, down_revision, 'd518aea02c0bc0a3bdd83367cc12111f890fb13442147caad1f2b5100b72cfc8')


def downgrade() -> None:
    raise RuntimeError("Restore the database from a backup to roll back tariff history.")
