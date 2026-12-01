from pathlib import Path

from alembic import op

from turnix.migrations import apply_revision

revision = '6d183a3228fda0bc086e8c1f0d21e0f5'
down_revision = 'cd76e61b7ea1a952563bc0dd5fbf0034'


def upgrade() -> None:
    archive = Path(__file__).resolve().parent.parent
    apply_revision(op.get_bind(), archive, revision, down_revision, '6d183a3228fda0bc086e8c1f0d21e0f535545d7ed40e1d101fff22d67d62d2c9')


def downgrade() -> None:
    raise RuntimeError("Restore the database from a backup to roll back tariff history.")
