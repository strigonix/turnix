from alembic import op
from sqlalchemy import Boolean, Column, String, inspect

from turnix.fiscal_storage import regional_documents, regional_scans

revision = "0005_canary_fiscal"
down_revision = "0004_fiscal_ingestion"


def upgrade() -> None:
    conn = op.get_bind()
    schema = inspect(conn)
    columns = {column["name"]: column for column in schema.get_columns("boe_fiscal_publications")}
    if "corrects" not in columns:
        op.add_column("boe_fiscal_publications", Column("corrects", String(30)))
    if not columns["xml_url"]["nullable"]:
        op.alter_column(
            "boe_fiscal_publications", "xml_url", existing_type=String(512), nullable=True
        )
    if "verified" not in {c["name"] for c in schema.get_columns("boe_fiscal_measures")}:
        op.add_column(
            "boe_fiscal_measures",
            Column("verified", Boolean(), nullable=False, server_default="1"),
        )
    regional_documents.create(conn, checkfirst=True)
    regional_scans.create(conn, checkfirst=True)


def downgrade() -> None:
    raise RuntimeError("Restore a database backup to roll back Canary fiscal ingestion.")
