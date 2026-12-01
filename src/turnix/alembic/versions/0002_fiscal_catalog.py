from alembic import op
from sqlalchemy import insert, select

from turnix.schema_v1 import fiscal_rule_sources, fiscal_rules, fiscal_sources
from turnix.taxes import FISCAL_CATALOG_V1

revision = "0002_fiscal_catalog"
down_revision = "0001_schema"


def upgrade() -> None:
    conn = op.get_bind()
    if conn.scalar(select(fiscal_rules.c.id).limit(1)) is not None:
        return
    sources = {
        url: index
        for index, url in enumerate(
            sorted({url for rule in FISCAL_CATALOG_V1 for url in rule.tax.sources}), start=1
        )
    }
    conn.execute(insert(fiscal_sources), [{"id": id_, "url": url} for url, id_ in sources.items()])
    for id_, rule in enumerate(FISCAL_CATALOG_V1, start=1):
        tax = rule.tax
        conn.execute(
            insert(fiscal_rules).values(
                id=id_,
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
        conn.execute(
            insert(fiscal_rule_sources),
            [
                {"rule_id": id_, "position": position, "source_id": sources[url]}
                for position, url in enumerate(tax.sources)
            ],
        )


def downgrade() -> None:
    raise RuntimeError("Restore the database from a backup to roll back fiscal rules.")
