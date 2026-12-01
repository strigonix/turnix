from alembic import op

revision = "0006_failure_resolution"
down_revision = "0005_canary_fiscal"


def upgrade() -> None:
    op.execute("""
        ALTER TABLE boe_update_failures
          ADD COLUMN resolved_at_utc DATETIME NULL,
          ADD COLUMN resolution_note VARCHAR(1000) NULL,
          ADD INDEX ix_boe_failures_resolution (resolved_at_utc, occurred_at_utc, id)
    """)


def downgrade() -> None:
    raise RuntimeError("Restore a database backup to roll back failure resolution.")
