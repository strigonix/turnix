from pathlib import Path

from alembic import op

from turnix.migrations import apply_revision

revision = '583fd0573b40a1d69f4fdf1c4be4c0d5'
down_revision = '0000_boe'


def upgrade() -> None:
    archive = Path(__file__).resolve().parent.parent
    apply_revision(op.get_bind(), archive, revision, down_revision, '583fd0573b40a1d69f4fdf1c4be4c0d593564a7ceed304f8b0f8a3fc69102b49')


def downgrade() -> None:
    raise RuntimeError("Restore the database from a backup to roll back tariff history.")
