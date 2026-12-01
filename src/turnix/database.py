import hashlib
import secrets
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

from sqlalchemy import create_engine, insert, inspect, select, text, update
from sqlalchemy.engine import URL, Connection, make_url
from sqlalchemy.exc import SQLAlchemyError

from turnix.config import MIGRATIONS_DIR
from turnix.fiscal_rules import FiscalPublication, effective_catalog
from turnix.fiscal_storage import (
    FiscalEvidence,
    FiscalReview,
    already_stored,
    fiscal_documents,
    fiscal_scan_days,
    load_publications,
    regional_documents,
    regional_scans,
)
from turnix.migrations import MigrationArchive, MigrationError
from turnix.models import (
    IslandTariffAmount,
    Publication,
    PublishedTariffAmount,
    Source,
    TariffAmount,
    TaxRate,
)
from turnix.operations import reconcile_abandoned
from turnix.schema_compatibility import schema_compatible
from turnix.schema_v1 import (
    failures,
    fiscal_rule_sources,
    fiscal_rules,
    fiscal_sources,
    publications,
    scan_days,
    sync_state,
    tariff_periods,
    tariff_rates,
    tokens,
    xml_documents,
)
from turnix.taxes import FiscalCatalog, FiscalRule


def utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


@dataclass(frozen=True, slots=True)
class Evidence:
    publication: Publication
    xml: bytes


@dataclass(frozen=True, slots=True)
class Scan:
    day: date
    has_diary: bool
    evidence: list[Evidence]


@dataclass(frozen=True, slots=True)
class Access:
    allowed: bool
    retry_after: int | None = None


class PublicationConflict(ValueError):
    pass


class Database:
    def __init__(self, database_url: str, migrations_dir: Path = MIGRATIONS_DIR) -> None:
        self.archive = MigrationArchive(migrations_dir)
        url: URL = make_url(database_url)
        if url.drivername != "mysql+pymysql" or not url.database:
            raise ValueError("Use a mysql+pymysql URL with a MariaDB database name.")
        self.lock_name = "turnix:" + hashlib.sha256(url.database.encode()).hexdigest()[:48]
        self.engine = create_engine(
            url,
            pool_pre_ping=True,
            hide_parameters=True,
            connect_args={"connect_timeout": 5, "read_timeout": 15, "write_timeout": 15},
        )

    @contextmanager
    def lock(self, name: str, timeout: int) -> Iterator[Connection | None]:
        with self.engine.connect() as conn:
            params = {"name": f"{self.lock_name}:{name}", "timeout": timeout}
            try:
                acquired = conn.scalar(text("SELECT GET_LOCK(:name, :timeout)"), params) == 1
                conn.commit()
                yield conn if acquired else None
            finally:
                # The advisory lock belongs to the physical connection, not its transaction.
                conn.invalidate()

    @contextmanager
    def migration_connection(self) -> Iterator[Connection]:
        with self.archive.lock(), self.lock("schema", 30) as conn:
            if conn is None:
                raise MigrationError("Timed out locking the database for migrations.")
            yield conn

    def initialize(self) -> None:
        with self.lock("operations", 10) as operation:
            if operation is None:
                raise MigrationError("Another critical operation is active.")
            with operation.begin():
                ledger_exists = inspect(operation).has_table("turnix_operations")
            if ledger_exists:
                reconcile_abandoned(operation)
            with self.migration_connection() as conn:
                self.archive.initialize(conn)

    def schema_ready(self) -> bool:
        """Read the schema compatibility marker without applying migrations."""
        try:
            with self.engine.connect() as connection:
                return schema_compatible(connection)
        except SQLAlchemyError:
            return False

    def require_schema(self) -> None:
        """Refuse writes when the database has not been provisioned."""
        if not self.schema_ready():
            raise MigrationError("Run turnix migrate with the migration account first.")

    def fiscal_catalog(self) -> FiscalCatalog:
        return effective_catalog(self.seeded_fiscal_catalog(), self.fiscal_publications())

    def fiscal_publications(self) -> list[FiscalPublication]:
        with self.engine.connect() as conn:
            return load_publications(conn)

    def fiscal_scanned(self, since: date, until: date) -> dict[date, bool]:
        with self.engine.connect() as conn:
            return {
                row.publication_day: row.has_diary
                for row in conn.execute(
                    select(fiscal_scan_days).where(
                        fiscal_scan_days.c.publication_day.between(since, until)
                    )
                )
            }

    def official_xml(self, boe_id: str) -> bytes | None:
        with self.engine.connect() as conn:
            result: bytes | None = conn.scalar(
                select(fiscal_documents.c.xml).where(fiscal_documents.c.boe_id == boe_id)
            )
            if result is None:
                result = conn.scalar(
                    select(xml_documents.c.xml).where(xml_documents.c.boe_id == boe_id)
                )
            return result

    def regional_issues(self) -> set[str]:
        with self.engine.connect() as conn:
            return set(conn.scalars(select(regional_scans.c.issue)))

    def regional_pdf(self, boe_id: str) -> bytes | None:
        with self.engine.connect() as conn:
            result: bytes | None = conn.scalar(
                select(regional_documents.c.pdf).where(regional_documents.c.boe_id == boe_id)
            )
            return result

    def save_fiscal_scans(
        self,
        scans: list[tuple[date, bool]],
        evidence: list[FiscalEvidence],
        reviews: Sequence[FiscalReview] = (),
        *,
        boc_issues: Sequence[str] = (),
    ) -> None:
        with self.migration_connection() as conn:
            self.archive.upgrade(conn)
            with conn.begin():
                stored = {
                    row.publication_day: row.has_diary
                    for row in conn.execute(
                        select(fiscal_scan_days).where(
                            fiscal_scan_days.c.publication_day.in_([day for day, _ in scans])
                        )
                    )
                }
                changes = [
                    (day, available)
                    for day, available in scans
                    if day not in stored or (available and not stored[day])
                ]
                pending = [item for item in evidence if not already_stored(conn, item)]
                new_reviews = [item for item in reviews if not self._has_fiscal_review(conn, item)]
                checked = set(conn.scalars(select(regional_scans.c.issue)))
                self.archive.add_fiscal(
                    conn,
                    changes,
                    pending,
                    new_reviews,
                    [issue for issue in boc_issues if issue not in checked],
                )

    @staticmethod
    def _has_fiscal_review(conn: Connection, item: FiscalReview) -> bool:
        return (
            conn.scalar(
                select(failures.c.id)
                .where(
                    failures.c.phase == "fiscal_document",
                    failures.c.publication_day == item.published_on,
                    failures.c.boe_id == item.boe_id,
                    failures.c.reason == item.reason,
                )
                .limit(1)
            )
            is not None
        )

    @staticmethod
    def _save_fiscal_review(conn: Connection, item: FiscalReview) -> None:
        if not Database._has_fiscal_review(conn, item):
            conn.execute(
                insert(failures).values(
                    occurred_at_utc=utc_now(),
                    publication_day=item.published_on,
                    phase="fiscal_document",
                    boe_id=item.boe_id,
                    reason=item.reason,
                )
            )

    def seeded_fiscal_catalog(self) -> FiscalCatalog:
        statement = (
            select(fiscal_rules, fiscal_sources.c.url)
            .select_from(fiscal_rules.outerjoin(fiscal_rule_sources).outerjoin(fiscal_sources))
            .order_by(fiscal_rules.c.id, fiscal_rule_sources.c.position)
        )
        rules: dict[int, FiscalRule] = {}
        with self.engine.connect() as conn:
            for row in conn.execute(statement).mappings():
                if row.id not in rules:
                    rules[row.id] = FiscalRule.model_validate(
                        {
                            "regime": row.regime,
                            "tax_use": None if row.tax_use == "all" else row.tax_use,
                            "tax": TaxRate.model_validate(
                                dict(row)
                                | {
                                    "name": row.tax_name,
                                    "rate": Decimal(format(row.rate.normalize(), "f")),
                                    "sources": [],
                                }
                            ),
                        }
                    )
                if row.url is not None:
                    rules[row.id].tax.sources.append(row.url)
        return tuple(rules.values())

    def create_token(self, label: str, role: Literal["user", "owner"]) -> str:
        plain = secrets.token_urlsafe(32)
        with self.engine.begin() as conn:
            conn.execute(
                insert(tokens).values(
                    label=label,
                    role=role,
                    created_at_utc=utc_now(),
                    token_sha256=hashlib.sha256(plain.encode()).digest(),
                )
            )
        return plain

    def authorize(self, plain: str) -> Access:
        if len(plain) != 43 or not plain.isascii():
            return Access(False)
        digest = hashlib.sha256(plain.encode()).digest()
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    select(tokens).where(tokens.c.token_sha256 == digest).with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if row is None or row["revoked_at_utc"] is not None:
                return Access(False)
            if row["role"] == "owner":
                return Access(True)
            if row["role"] != "user":
                return Access(False)
            now = utc_now()
            previous: datetime | None = row["previous_request_utc"]
            if previous is not None:
                seconds = int((previous + timedelta(hours=1) - now).total_seconds())
                if seconds > 0:
                    return Access(False, seconds)
            conn.execute(
                update(tokens)
                .where(tokens.c.id == row["id"])
                .values(previous_request_utc=row["latest_request_utc"], latest_request_utc=now)
            )
            return Access(True)

    def publications(self) -> list[Publication]:
        statement = (
            select(
                publications,
                tariff_periods.c.valid_from,
                tariff_periods.c.valid_until,
                tariff_periods.c.declared_valid_until,
                tariff_periods.c.rates_source_boe_id,
                tariff_periods.c.product,
                tariff_periods.c.geography,
                tariff_rates.c.label,
                tariff_rates.c.api_tariff,
                tariff_rates.c.consumption_band,
                tariff_rates.c.fixed_eur_per_customer_month,
                tariff_rates.c.variable_cents_per_kwh,
            )
            .select_from(
                publications.join(
                    tariff_periods, publications.c.boe_id == tariff_periods.c.boe_id
                ).outerjoin(tariff_rates)
            )
            .order_by(
                tariff_periods.c.valid_from,
                publications.c.published_on,
                publications.c.boe_id,
                tariff_periods.c.geography,
                tariff_periods.c.product,
                tariff_rates.c.position,
            )
        )
        values: dict[str, Publication] = {}
        with self.engine.connect() as conn:
            for row in conn.execute(statement).mappings():
                boe_id = row["boe_id"]
                if boe_id not in values:
                    values[boe_id] = Publication(
                        source=Source.model_validate(dict(row)),
                        effective_from=row["valid_from"],
                        corrects=row["corrects"],
                        continues_boe_id=row["continues_boe_id"],
                        tariffs=[],
                    )
                publication = values[boe_id]
                if row["rates_source_boe_id"] is not None:
                    publication.insular_rate_source = row["rates_source_boe_id"]
                    continue
                fixed = Decimal(format(row["fixed_eur_per_customer_month"].normalize(), "f"))
                variable = Decimal(format(row["variable_cents_per_kwh"].normalize(), "f"))
                if row["geography"] == "national":
                    publication.effective_until = row["declared_valid_until"]
                    if row["api_tariff"] is None:
                        publication.additional_tariffs.append(
                            PublishedTariffAmount(
                                label=row["label"],
                                fixed=fixed,
                                variable_cents=variable,
                                consumption_band=row["consumption_band"],
                            )
                        )
                    else:
                        publication.tariffs.append(
                            TariffAmount(
                                tariff=row["api_tariff"],
                                fixed=fixed,
                                variable_cents=variable,
                                consumption_band=row["consumption_band"],
                            )
                        )
                else:
                    if publication.island_tariffs is None:
                        publication.island_tariffs = []
                    publication.island_tariffs.append(
                        IslandTariffAmount(
                            product=row["product"],
                            geography=row["geography"],
                            label=row["label"],
                            fixed=fixed,
                            variable_cents=variable,
                            consumption_band=row["consumption_band"],
                            valid_until=row["valid_until"],
                        )
                    )
        return list(values.values())

    def complete_through(self) -> date | None:
        with self.engine.connect() as conn:
            result: date | None = conn.scalar(
                select(sync_state.c.complete_through).where(sync_state.c.id == 1)
            )
            return result

    def complete_sync(self, day: date) -> None:
        self.save_scans([], complete_through=day)

    @staticmethod
    def _complete_sync(conn: Connection, day: date) -> None:
        previous = conn.scalar(select(sync_state.c.complete_through).where(sync_state.c.id == 1))
        if previous is None:
            conn.execute(insert(sync_state).values(id=1, complete_through=day))
        elif previous < day:
            conn.execute(
                update(sync_state).where(sync_state.c.id == 1).values(complete_through=day)
            )

    def scanned(self, since: date, until: date) -> set[date]:
        with self.engine.connect() as conn:
            return set(
                conn.scalars(
                    select(scan_days.c.publication_day).where(
                        scan_days.c.publication_day.between(since, until)
                    )
                )
            )

    def record_failure(self, day: date, phase: str, boe_id: str | None, reason: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                insert(failures).values(
                    occurred_at_utc=utc_now(),
                    publication_day=day,
                    phase=phase,
                    boe_id=boe_id,
                    reason=reason,
                )
            )

    def save_scan(self, day: date, has_diary: bool, evidence: list[Evidence]) -> None:
        self.save_scans([Scan(day, has_diary, evidence)])

    def save_scans(self, scans: list[Scan], *, complete_through: date | None = None) -> None:
        with self.migration_connection() as conn:
            self.archive.upgrade(conn)
            with conn.begin():
                changed = []
                for scan in scans:
                    stored = conn.scalar(
                        select(scan_days.c.has_diary).where(scan_days.c.publication_day == scan.day)
                    )
                    evidence = [
                        entry for entry in scan.evidence if not self._already_stored(conn, entry)
                    ]
                    has_diary = bool(stored or scan.has_diary)
                    if stored != has_diary or evidence:
                        changed.append(Scan(scan.day, has_diary, evidence))
                previous = conn.scalar(
                    select(sync_state.c.complete_through).where(sync_state.c.id == 1)
                )
                if (
                    previous is not None
                    and complete_through is not None
                    and previous >= complete_through
                ):
                    complete_through = None
                self.archive.add(conn, changed, complete_through=complete_through)

    @staticmethod
    def _save_scan(conn: Connection, scan: Scan) -> None:
        statement = select(scan_days.c.publication_day).where(
            scan_days.c.publication_day == scan.day
        )
        if conn.scalar(statement) is None:
            conn.execute(
                insert(scan_days).values(
                    publication_day=scan.day, has_diary=scan.has_diary, scanned_at_utc=utc_now()
                )
            )
        else:
            conn.execute(
                update(scan_days)
                .where(scan_days.c.publication_day == scan.day)
                .values(has_diary=scan.has_diary, scanned_at_utc=utc_now())
            )

    @staticmethod
    def _already_stored(conn: Connection, evidence: Evidence) -> bool:
        boe_id = evidence.publication.source.boe_id
        existing = conn.scalar(
            select(xml_documents.c.xml_sha256).where(xml_documents.c.boe_id == boe_id)
        )
        if existing is None:
            return False
        if existing != hashlib.sha256(evidence.xml).hexdigest():
            raise PublicationConflict("Evidence changed without a new BOE identifier.")
        return True

    @staticmethod
    def _save_document(conn: Connection, evidence: Evidence) -> None:
        if Database._already_stored(conn, evidence):
            return
        pub = evidence.publication
        boe_id = pub.source.boe_id
        entries = conn.execute(
            select(publications.c.boe_id, publications.c.corrects, publications.c.published_on)
            .join(tariff_periods, publications.c.boe_id == tariff_periods.c.boe_id)
            .where(
                tariff_periods.c.valid_from == pub.effective_from,
                tariff_periods.c.geography == "national",
            )
        ).all()
        superseded = {entry.corrects for entry in entries if entry.corrects}
        active = [entry for entry in entries if entry.boe_id not in superseded]
        if pub.tariffs and (active or pub.corrects):
            if len(active) != 1 or active[0].boe_id != pub.corrects:
                raise PublicationConflict("Overlapping tariff has no unambiguous BOE correction.")
            if active[0].published_on > pub.source.published_on:
                raise PublicationConflict("A correction predates the publication it references.")
        conn.execute(
            insert(publications).values(
                **pub.source.model_dump(),
                corrects=pub.corrects,
                continues_boe_id=pub.continues_boe_id,
            )
        )
        conn.execute(
            insert(xml_documents).values(
                boe_id=boe_id,
                xml=evidence.xml,
                xml_sha256=hashlib.sha256(evidence.xml).hexdigest(),
                saved_at_utc=utc_now(),
            )
        )
        groups: dict[tuple[str, str], Sequence[TariffAmount | PublishedTariffAmount]] = {}
        if pub.tariffs or pub.additional_tariffs:
            groups["natural_gas", "national"] = [*pub.tariffs, *pub.additional_tariffs]
        regional: dict[tuple[str, str], list[IslandTariffAmount]] = {}
        for rate in pub.island_tariffs or []:
            regional.setdefault((rate.product, rate.geography), []).append(rate)
        if pub.insular_rate_source is not None:
            source_start = (
                pub.effective_from
                if (pub.insular_rate_source == boe_id and ("natural_gas", "national") in groups)
                else conn.scalar(
                    select(tariff_periods.c.valid_from).where(
                        tariff_periods.c.boe_id == pub.insular_rate_source,
                        tariff_periods.c.product == "natural_gas",
                        tariff_periods.c.geography == "national",
                    )
                )
            )
            scope = ("manufactured_gas_or_propanated_air", "insular_transition")
            if source_start is None or source_start > pub.effective_from or scope in regional:
                raise PublicationConflict("The insular tariff reference has no matching schedule.")
            groups[scope] = ()
        groups.update(regional)
        for (product, geography), amounts in groups.items():
            key = {"boe_id": boe_id, "product": product, "geography": geography}
            conn.execute(
                insert(tariff_periods).values(
                    **key,
                    valid_from=pub.effective_from,
                    valid_until=pub.effective_until,
                    declared_valid_until=pub.effective_until,
                    rates_source_boe_id=None if amounts else pub.insular_rate_source,
                )
            )
            if not amounts:
                continue
            conn.execute(
                insert(tariff_rates),
                [
                    {
                        **key,
                        "position": position,
                        "label": amount.tariff
                        if isinstance(amount, TariffAmount)
                        else amount.label,
                        "api_tariff": amount.tariff if isinstance(amount, TariffAmount) else None,
                        "consumption_band": amount.consumption_band,
                        "fixed_eur_per_customer_month": amount.fixed,
                        "variable_cents_per_kwh": amount.variable_cents,
                    }
                    for position, amount in enumerate(amounts)
                ],
            )

    @staticmethod
    def _refresh_tariff_periods(conn: Connection) -> None:
        rows = conn.execute(select(tariff_periods)).mappings().all()
        series: dict[tuple[str, str], set[date]] = {}
        insular_dates: set[date] = set()
        for row in rows:
            series.setdefault((row.product, row.geography), set()).add(row.valid_from)
            if row.geography != "national":
                insular_dates.add(row.valid_from)

        for row in rows:
            dates = series[row.product, row.geography]
            # A later insular publication can replace a Canary-specific natural gas table.
            if row.geography == "canary_islands":
                dates = insular_dates
            successors = [day for day in dates if day > row.valid_from]
            if row.declared_valid_until is not None:
                successors.append(row.declared_valid_until)
            end = min(successors, default=None)
            if end != row.valid_until:
                conn.execute(
                    update(tariff_periods)
                    .where(
                        tariff_periods.c.boe_id == row.boe_id,
                        tariff_periods.c.product == row.product,
                        tariff_periods.c.geography == row.geography,
                    )
                    .values(valid_until=end)
                )
