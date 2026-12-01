from alembic import op

from turnix.schema_v1 import metadata

revision = "0001_schema"
down_revision = None


def upgrade() -> None:
    metadata.create_all(op.get_bind())
    op.execute("""
        CREATE OR REPLACE VIEW effective_tariff_rates AS
        SELECT p.boe_id, p.product, p.geography, p.valid_from, p.valid_until,
               r.boe_id AS rates_boe_id, r.position, r.label, r.consumption_band,
               r.fixed_eur_per_customer_month, r.variable_cents_per_kwh
        FROM tariff_periods AS p
        JOIN tariff_rates AS r
          ON r.boe_id = COALESCE(p.rates_source_boe_id, p.boe_id)
         AND r.product = IF(p.rates_source_boe_id IS NULL, p.product, 'natural_gas')
         AND r.geography = IF(p.rates_source_boe_id IS NULL, p.geography, 'national')
    """)


def downgrade() -> None:
    raise RuntimeError("Restore a database backup to roll back the baseline schema.")
