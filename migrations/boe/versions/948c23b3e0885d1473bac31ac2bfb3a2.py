from pathlib import Path

from alembic import op

from turnix.migrations import apply_revision

revision = '948c23b3e0885d1473bac31ac2bfb3a2'
down_revision = 'afdd35d13dca0e34f853acdeda347c47'


def upgrade() -> None:
    archive = Path(__file__).resolve().parent.parent
    apply_revision(op.get_bind(), archive, revision, down_revision, '948c23b3e0885d1473bac31ac2bfb3a214e2b238323f9d3f530723c2ca34a76f')


def downgrade() -> None:
    raise RuntimeError("Restore the database from a backup to roll back tariff history.")
