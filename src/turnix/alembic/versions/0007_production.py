"""Add the production schema contract and shared operation ledger."""

from alembic import op

revision = "0007_production"
down_revision = "0006_failure_resolution"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS turnix_operations (
            operation_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
            kind ENUM('ingest', 'backup', 'deploy') NOT NULL,
            state ENUM('queued', 'running', 'succeeded', 'failed', 'recovery_required') NOT NULL,
            owner VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
            requested_at_utc DATETIME(6) NOT NULL,
            started_at_utc DATETIME(6) NULL,
            finished_at_utc DATETIME(6) NULL,
            heartbeat_at_utc DATETIME(6) NULL,
            outcome VARCHAR(32) CHARACTER SET ascii NULL,
            INDEX ix_turnix_operations_state (state, requested_at_utc)
        ) ENGINE=InnoDB
    """)
    op.execute("""
        CREATE TABLE IF NOT EXISTS turnix_schema (
            id TINYINT PRIMARY KEY CHECK (id = 1),
            schema_level INT NOT NULL,
            minimum_runtime_level INT NOT NULL,
            CHECK (minimum_runtime_level BETWEEN 1 AND schema_level)
        ) ENGINE=InnoDB
    """)
    op.execute("""
        INSERT INTO turnix_schema (id, schema_level, minimum_runtime_level)
        VALUES (1, 7, 7)
        ON DUPLICATE KEY UPDATE id = id
    """)


def downgrade() -> None:
    raise RuntimeError("Restore a database backup to roll back the production schema.")
