import hashlib
from dataclasses import dataclass
from datetime import date

from pydantic import BaseModel
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    ForeignKey,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Table,
    Text,
    delete,
    insert,
    select,
)
from sqlalchemy.dialects.mysql import MEDIUMBLOB
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.engine import Connection

from turnix.fiscal_indices import IndexObservation
from turnix.fiscal_rules import FiscalMeasure, FiscalPublication
from turnix.models import TaxRate
from turnix.taxes import FiscalRule

metadata = MetaData()
fiscal_publications = Table(
    "boe_fiscal_publications",
    metadata,
    Column("boe_id", String(30), primary_key=True),
    Column("published_on", Date, nullable=False),
    Column("title", Text, nullable=False),
    Column("html_url", String(512), nullable=False),
    Column("xml_url", String(512)),
    Column("corrects", String(30)),
    mysql_engine="InnoDB",
)
fiscal_documents = Table(
    "boe_fiscal_xml",
    metadata,
    Column("boe_id", ForeignKey("boe_fiscal_publications.boe_id"), primary_key=True),
    Column("xml_sha256", String(64), nullable=False),
    Column("xml", MEDIUMBLOB, nullable=False),
    mysql_engine="InnoDB",
)
regional_documents = Table(
    "boc_fiscal_pdf",
    metadata,
    Column("boe_id", ForeignKey("boe_fiscal_publications.boe_id"), primary_key=True),
    Column("sha256", String(64), nullable=False),
    Column("pdf", MEDIUMBLOB, nullable=False),
    mysql_engine="InnoDB",
)
regional_scans = Table(
    "boc_fiscal_scan_issues",
    metadata,
    Column("issue", String(12), primary_key=True),
    mysql_engine="InnoDB",
)

fiscal_measures = Table(
    "boe_fiscal_measures",
    metadata,
    Column("boe_id", ForeignKey("boe_fiscal_publications.boe_id"), primary_key=True),
    Column("position", SmallInteger, primary_key=True),
    Column("regime", String(12), nullable=False),
    Column("tax_name", String(24), nullable=False),
    Column("tax_use", String(32)),
    Column("unit", String(8), nullable=False),
    Column("rate", Numeric(12, 6), nullable=False),
    Column("basis", String(20), nullable=False),
    Column("valid_from", Date, nullable=False),
    Column("valid_until", Date, nullable=False),
    Column("reference", String(20)),
    Column("temporary", Boolean, nullable=False),
    Column("verified", Boolean, nullable=False, server_default="1"),
    mysql_engine="InnoDB",
)
fiscal_indices = Table(
    "boe_fiscal_indices",
    metadata,
    Column("boe_id", ForeignKey("boe_fiscal_publications.boe_id"), primary_key=True),
    Column("month", Date, primary_key=True),
    Column("variation", Numeric(12, 6), nullable=False),
    Column("source", String(512), nullable=False),
    mysql_engine="InnoDB",
)
fiscal_scan_days = Table(
    "boe_fiscal_scan_days",
    metadata,
    Column("publication_day", Date, primary_key=True),
    Column("has_diary", Boolean, nullable=False),
    mysql_engine="InnoDB",
)


@dataclass(frozen=True, slots=True)
class FiscalEvidence:
    publication: FiscalPublication
    document: bytes

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.document).hexdigest()


class FiscalReview(BaseModel):
    published_on: date
    boe_id: str
    reason: str


class FiscalEvidenceConflict(ValueError):
    pass


def load_publications(conn: Connection, boe_id: str | None = None) -> list[FiscalPublication]:
    statement = (
        select(fiscal_publications, *(c for c in fiscal_measures.c if c.name != "boe_id"))
        .select_from(fiscal_publications.outerjoin(fiscal_measures))
        .order_by(fiscal_publications.c.boe_id, fiscal_measures.c.position)
    )
    if boe_id is not None:
        statement = statement.where(fiscal_publications.c.boe_id == boe_id)
    publications: dict[str, FiscalPublication] = {}
    for row in conn.execute(statement).mappings():
        if row.boe_id not in publications:
            publications[row.boe_id] = FiscalPublication.model_validate(
                dict(row) | {"measures": []}
            )
        if row.position is None:
            continue
        rule = FiscalRule.model_validate(
            dict(row)
            | {
                "tax": TaxRate.model_validate(
                    dict(row)
                    | {
                        "name": row.tax_name,
                        "sources": [row.html_url],
                        "rate": format(row.rate.normalize(), "f"),
                    }
                )
            }
        )
        publications[row.boe_id].measures.append(
            FiscalMeasure(rule=rule, temporary=row.temporary, verified=row.verified)
        )
    indices = select(fiscal_indices).order_by(fiscal_indices.c.month)
    if boe_id is not None:
        indices = indices.where(fiscal_indices.c.boe_id == boe_id)
    for row in conn.execute(indices).mappings():
        publications[row.boe_id].indices.append(IndexObservation.model_validate(dict(row)))
    return list(publications.values())


def already_stored(conn: Connection, evidence: FiscalEvidence) -> bool:
    boe_id = evidence.publication.boe_id
    column = (
        regional_documents.c.sha256
        if evidence.publication.xml_url is None
        else fiscal_documents.c.xml_sha256
    )
    digest = conn.scalar(select(column).where(column.table.c.boe_id == boe_id))
    if digest is None:
        return False
    if digest != evidence.digest:
        raise FiscalEvidenceConflict("Fiscal evidence changed without a new BOE identifier.")
    return load_publications(conn, boe_id) == [evidence.publication]


def save_document(conn: Connection, evidence: FiscalEvidence) -> None:
    publication = evidence.publication
    if already_stored(conn, evidence):
        return
    row = mysql_insert(fiscal_publications).values(
        publication.model_dump(exclude={"measures", "indices"})
    )
    conn.execute(row.on_duplicate_key_update(title=row.inserted.title))
    if publication.xml_url is None:
        pdf = mysql_insert(regional_documents).values(
            boe_id=publication.boe_id, sha256=evidence.digest, pdf=evidence.document
        )
        conn.execute(pdf.on_duplicate_key_update(sha256=pdf.inserted.sha256))
    else:
        xml = mysql_insert(fiscal_documents).values(
            boe_id=publication.boe_id, xml_sha256=evidence.digest, xml=evidence.document
        )
        conn.execute(xml.on_duplicate_key_update(xml_sha256=xml.inserted.xml_sha256))
    conn.execute(delete(fiscal_indices).where(fiscal_indices.c.boe_id == publication.boe_id))
    if publication.indices:
        conn.execute(
            insert(fiscal_indices),
            [item.model_dump() | {"boe_id": publication.boe_id} for item in publication.indices],
        )
    conn.execute(delete(fiscal_measures).where(fiscal_measures.c.boe_id == publication.boe_id))
    if not publication.measures:
        return
    conn.execute(
        insert(fiscal_measures),
        [
            measure.rule.tax.model_dump(exclude={"name", "sources", "usage_percent"})
            | {
                "boe_id": publication.boe_id,
                "position": position,
                "regime": measure.rule.regime,
                "tax_name": measure.rule.tax.name,
                "tax_use": measure.rule.tax_use,
                "temporary": measure.temporary,
                "verified": measure.verified,
            }
            for position, measure in enumerate(publication.measures)
        ],
    )


def save_scan(conn: Connection, day: date, has_diary: bool) -> None:
    statement = mysql_insert(fiscal_scan_days).values(publication_day=day, has_diary=has_diary)
    conn.execute(statement.on_duplicate_key_update(has_diary=statement.inserted.has_diary))
