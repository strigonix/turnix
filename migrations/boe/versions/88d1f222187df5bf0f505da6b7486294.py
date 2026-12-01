from pathlib import Path

from alembic import op

from turnix.migrations import apply_revision

revision = '88d1f222187df5bf0f505da6b7486294'
down_revision = '583fd0573b40a1d69f4fdf1c4be4c0d5'


def upgrade() -> None:
    archive = Path(__file__).resolve().parent.parent
    apply_revision(op.get_bind(), archive, revision, down_revision, '88d1f222187df5bf0f505da6b7486294f5dae62d73cea547a173580180a49449')


def downgrade() -> None:
    raise RuntimeError("Restore the database from a backup to roll back tariff history.")
