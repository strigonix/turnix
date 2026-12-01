from alembic import op
from sqlalchemy import func, insert, select

from turnix.schema_v1 import fiscal_rule_sources, fiscal_rules, fiscal_sources
from turnix.taxes import HISTORICAL_FISCAL_CATALOG

revision = "0003_historical_fiscal_rules"
down_revision = "0002_fiscal_catalog"


def upgrade() -> None:
    conn = op.get_bind()
    next_rule_id = (conn.scalar(select(func.max(fiscal_rules.c.id))) or 0) + 1
    next_source_id = (conn.scalar(select(func.max(fiscal_sources.c.id))) or 0) + 1
    known_sources = {row.url: row.id for row in conn.execute(select(fiscal_sources)).mappings()}

    for rule in HISTORICAL_FISCAL_CATALOG:
        tax = rule.tax
        rule_id = next_rule_id
        next_rule_id += 1
        conn.execute(
            insert(fiscal_rules).values(
                id=rule_id,
                regime=rule.regime,
                tax_name=tax.name,
                tax_use=rule.tax_use or "all",
                unit=tax.unit,
                rate=tax.rate,
                basis=tax.basis,
                valid_from=tax.valid_from,
                valid_until=tax.valid_until,
                reference=tax.reference,
            )
        )
        links = []
        for position, url in enumerate(tax.sources):
            if url not in known_sources:
                known_sources[url] = next_source_id
                conn.execute(insert(fiscal_sources).values(id=next_source_id, url=url))
                next_source_id += 1
            links.append(
                {
                    "rule_id": rule_id,
                    "position": position,
                    "source_id": known_sources[url],
                }
            )
        conn.execute(insert(fiscal_rule_sources), links)


def downgrade() -> None:
    raise RuntimeError("Restore a database backup to roll back historical fiscal rules.")
