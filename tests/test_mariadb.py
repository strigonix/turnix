import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tarfile import open as tar_open
from typing import TYPE_CHECKING
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from turnix.app import create_app
from turnix.boe import BoeClient, backfill, ingest, scan_day
from turnix.config import Settings
from turnix.database import Database, Evidence, PublicationConflict
from turnix.migration_transfer import export_applied, import_applied
from turnix.migrations import MigrationArchive, MigrationError
from turnix.operations import OperationCoordinator, OperationsNeedRecovery
from turnix.schema_v1 import failures, xml_documents

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.engine import Connection

pytest_plugins = ("test_boe_history",)

pytestmark = pytest.mark.mariadb
CURRENT = "/api/v1/prices/current"
HISTORY = "/api/v1/prices/history"
QUERY = {"province_code": "47", "tax_use": "non_fuel_or_stationary_engine"}
DAY = date(2026, 10, 8)


@pytest.fixture
def database(migration_path: Path) -> Iterator[Database]:
    url = os.getenv("TURNIX_TEST_DB_URL")
    if url is None:
        pytest.skip("No disposable MariaDB configured.")
    db = Database(url, migration_path)
    db.initialize()
    try:
        yield db
    finally:
        db.engine.dispose()


@pytest.fixture(scope="session")
def migration_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("migrations")


def test_mariadb_end_to_end(
    database: Database,
    evidence_2026: list[Evidence],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("turnix.app.today", lambda: DAY)
    url = database.engine.url.render_as_string(hide_password=False)
    app = create_app(Settings(url, auto_ingest=False, migrations_dir=database.archive.path))
    with TestClient(app) as client:
        for evidence in evidence_2026:
            day = evidence.publication.source.published_on
            database.save_scan(day, has_diary=True, evidence=[evidence])
            database.save_scan(day, has_diary=True, evidence=[evidence])
        assert len(database.publications()) == 4
        assert client.get("/health/ready").status_code == 503
        database.complete_sync(DAY)
        assert client.get("/health/ready").status_code == 200

        owner = {"Authorization": f"Bearer {database.create_token('owner', 'owner')}"}
        for _ in range(3):
            response = client.get(CURRENT, params=QUERY, headers=owner)
            assert response.status_code == 200
            payload = response.json()
            assert [item["tariff"] for item in payload["prices"]] == ["TUR.1", "TUR.2", "TUR.3"]
            assert payload["prices"][0]["source"]["boe_id"] == "BOE-A-2026-20389"
            assert Decimal(payload["prices"][0]["variable"]["gross"]) == Decimal("0.066387739")
        params = {
            **QUERY,
            "tariff": "TUR.1",
            "from_date": "2026-01-01",
            "to_date": "2026-10-05",
            "page_size": "2",
        }
        response = client.get(HISTORY, params=params, headers=owner)
        assert response.status_code == 200
        assert response.json()["next_page"] == 2
        assert response.json()["prices"][0]["valid_from"] == "2026-10-01"
        assert (
            client.get(CURRENT, params={**QUERY, "province_code": "00"}, headers=owner).status_code
            == 422
        )

        user = {"Authorization": f"Bearer {database.create_token('user', 'user')}"}
        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = [
                pool.submit(client.get, path, params=query, headers=user)
                for path, query in (
                    (CURRENT, QUERY),
                    (HISTORY, params),
                    (CURRENT, QUERY),
                    (CURRENT, QUERY),
                    (CURRENT, QUERY),
                )
            ]
        responses = sorted((future.result() for future in futures), key=lambda x: x.status_code)
        assert [r.status_code for r in responses] == [200, 200, 429, 429, 429]
        assert all(1 <= int(r.headers["Retry-After"]) <= 3600 for r in responses[2:])
        with database.engine.connect() as connection:
            assert len(connection.execute(select(xml_documents.c.xml_sha256)).all()) == 4

        failure_day = date(2026, 10, 9)
        with httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, content=b"<unexpected/>"))
        ) as upstream:
            assert not scan_day(database, BoeClient(upstream), failure_day, set())
        with database.engine.connect() as connection:
            latest = connection.execute(select(failures).order_by(failures.c.id.desc())).first()
            assert latest is not None
            assert latest.phase == "summary" and latest.publication_day == failure_day
        assert client.get(CURRENT, params=QUERY, headers=owner).status_code == 200


def test_explicit_correction_and_atomic_conflict(
    database: Database,
    evidence_2026: list[Evidence],
) -> None:
    source = evidence_2026[-1]
    base = source.publication.model_copy(deep=True)
    base.effective_from = date(2026, 11, 15)
    base.source.boe_id = "BOE-A-2026-90098"
    first_day = date(2026, 11, 14)
    base.source.published_on = first_day
    database.save_scan(first_day, True, [Evidence(base, source.xml)])
    revisions = set(database.archive.versions.glob("*.py"))
    changed = base.model_copy(deep=True)
    changed.source.boe_id = "BOE-A-2026-90099"
    day = date(2026, 11, 16)
    changed.source.published_on = day
    entry = Evidence(changed, source.xml)
    with pytest.raises(PublicationConflict):
        database.save_scan(day, True, [entry])
    assert not database.scanned(day, day)
    assert set(database.archive.versions.glob("*.py")) == revisions
    changed.corrects = base.source.boe_id
    database.save_scan(day, True, [entry])
    assert day in database.scanned(day, day)
    assert any(item.corrects == base.source.boe_id for item in database.publications())


def test_backfill_resumes_and_finds_the_publication_before_the_target(
    database: Database, historical_sources: dict[str, bytes]
) -> None:
    since = date(2020, 1, 1)
    last_day = date(2020, 1, 2)
    requests: list[str] = []
    fail = True

    def fetch(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "/sumario/" in path:
            requests.append(path.rsplit("/", 1)[-1])
        if fail and path.endswith("/20200101"):
            return httpx.Response(400)
        data = historical_sources.get(str(request.url))
        return httpx.Response(200, content=data) if data else httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        boe = BoeClient(client)
        assert not backfill(database, boe, since, last_day)
        assert database.scanned(since, last_day) == {last_day}
        assert requests == ["20200102", "20200101"]

        requests.clear()
        fail = False
        assert backfill(database, boe, since, last_day)
        assert requests == ["20200101", "20191231", "20191230"]
        assert any(pub.effective_from == since for pub in database.publications())

        revisions = set(database.archive.versions.glob("*.py"))
        requests.clear()
        assert backfill(database, boe, since, last_day)
        assert not requests
        assert set(database.archive.versions.glob("*.py")) == revisions

    url = database.engine.url.render_as_string(hide_password=False)
    app = create_app(Settings(url, auto_ingest=False, migrations_dir=database.archive.path))
    with TestClient(app) as client:
        token = database.create_token("history", "owner")
        response = client.get(
            HISTORY,
            params={**QUERY, "from_date": since.isoformat(), "to_date": last_day.isoformat()},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert {item["tariff"] for item in response.json()["prices"]} == {"TUR.1", "TUR.2"}
        assert {item["gross_status"] for item in response.json()["prices"]} == {"available"}


def test_descending_scan_applies_early_tariffs_and_their_erratum(
    database: Database, historical_sources: dict[str, bytes]
) -> None:
    since = date(2008, 7, 1)
    last_day = date(2008, 10, 14)

    def fetch(request: httpx.Request) -> httpx.Response:
        data = historical_sources.get(str(request.url))
        return httpx.Response(200, content=data) if data else httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        assert backfill(database, BoeClient(client), since, last_day)
    publications = {pub.source.boe_id: pub for pub in database.publications()}
    assert publications["BOE-A-2008-11701"].effective_from == date(2008, 7, 12)
    correction = publications["BOE-A-2008-16488"]
    assert correction.corrects == "BOE-A-2008-16385"
    assert correction.tariffs[0].fixed == Decimal("2.56")
    assert database.scanned(since, last_day) >= {since, last_day}


def test_archive_recovers_a_revision_when_database_commit_is_interrupted(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    day = date(2026, 12, 20)
    upgrade = database.archive._upgrade
    before = set(database.archive.versions.glob("*.py"))

    def interrupted(conn: Connection, target: str) -> None:
        upgrade(conn, target)
        if target != "head":
            raise MigrationError("Simulated interruption before the SQL transaction commits.")

    with monkeypatch.context() as patch:
        patch.setattr(database.archive, "_upgrade", interrupted)
        with pytest.raises(MigrationError):
            database.save_scan(day, False, [])
    assert not database.scanned(day, day)
    pending = set(database.archive.versions.glob("*.py")) - before
    assert len(pending) == 1
    pending_id = next(iter(pending)).stem
    committed_only = BytesIO()
    export_applied(database, committed_only)
    with tar_open(fileobj=BytesIO(committed_only.getvalue())) as exported:
        assert f"versions/{pending_id}.py" not in exported.getnames()
        assert f"payloads/{pending_id}.json.gz" not in exported.getnames()

    database.initialize()
    assert database.scanned(day, day) == {day}
    output = BytesIO()
    export_applied(database, output)
    with tar_open(fileobj=BytesIO(output.getvalue())) as exported:
        files = set(exported.getnames())
    revisions = {path.stem for path in database.archive.versions.glob("*.py")}
    assert files == {"manifest.json"} | {
        filename
        for revision in revisions
        for filename in (f"payloads/{revision}.json.gz", f"versions/{revision}.py")
    }


def test_runtime_ingestion_publishes_new_prices_through_the_api(
    database: Database,
    historical_sources: dict[str, bytes],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    url = os.getenv("TURNIX_RUNTIME_TEST_DB_URL")
    if url is None:
        pytest.skip("No disposable DML-only account configured.")
    assert make_url(url).database == database.engine.url.database
    runtime = Database(url, database.archive.path)
    publication_day = date(2022, 12, 28)
    monkeypatch.setattr("turnix.boe.BOE_START", publication_day)
    monkeypatch.setattr("turnix.app.today", lambda: date(2023, 1, 1))

    def fetch(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=historical_sources[str(request.url)])

    try:
        assert "BOE-A-2022-22692" not in {p.source.boe_id for p in runtime.publications()}
        before = set(runtime.archive.versions.glob("*.py"))
        with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
            boe = BoeClient(client)
            assert ingest(runtime, boe, publication_day)
            revisions = set(runtime.archive.versions.glob("*.py"))
            assert revisions > before
            assert ingest(runtime, boe, publication_day)
            assert set(runtime.archive.versions.glob("*.py")) == revisions

        app = create_app(Settings(url, auto_ingest=False, migrations_dir=runtime.archive.path))
        token = runtime.create_token("Restricted ingestion", "owner")
        with TestClient(app) as client:
            response = client.get(
                CURRENT, params=QUERY, headers={"Authorization": f"Bearer {token}"}
            )
        assert response.status_code == 200
        tariff = next(item for item in response.json()["prices"] if item["tariff"] == "TUR.2")
        assert tariff["source"]["boe_id"] == "BOE-A-2022-22692"
        assert Decimal(tariff["variable"]["net"]) == Decimal("0.06753009")

        bundle = BytesIO()
        export_applied(runtime, bundle)
        bundle.seek(0)
        checkout = MigrationArchive(tmp_path / "checkout")
        assert import_applied(bundle, checkout) == len(revisions)
        assert set(p.name for p in checkout.versions.glob("*.py")) == {p.name for p in revisions}
    finally:
        runtime.engine.dispose()


def test_fiscal_backfill_uses_an_independent_checkpoint(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_fiscal_boe import BOE_ID, DAY, document

    from turnix.fiscal_ingest import scan_fiscal

    monkeypatch.setattr("turnix.fiscal_ingest.OPENING_SOURCES", [])
    database.save_scan(DAY, True, [])
    assert DAY in database.scanned(DAY, DAY)
    assert database.fiscal_scanned(DAY, DAY) == {}
    xml = document("""
      <p class="articulo">Artículo 21. Tipo del Impuesto sobre el Valor Añadido
      para gas natural.</p>
      <p>Con efectos desde el 1 de enero de 2024 y vigencia hasta el 31 de marzo de 2024,
        se aplicará el tipo del 10 por ciento del Impuesto sobre el Valor Añadido a las entregas,
        importaciones y adquisiciones intracomunitarias de gas natural.</p>
    """)
    calls: list[str] = []

    def fetch(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/20231228"):
            return httpx.Response(
                200,
                text=f"""<response><status><code>200</code></status>
              <data><sumario><metadatos><fecha_publicacion>20231228</fecha_publicacion></metadatos>
              <diario><seccion codigo="1"><departamento><item>
              <identificador>{BOE_ID}</identificador><titulo>Ley de medidas fiscales</titulo>
              <url_html>https://www.boe.es/diario_boe/txt.php?id={BOE_ID}</url_html>
              <url_xml>https://www.boe.es/diario_boe/xml.php?id={BOE_ID}</url_xml>
              </item></departamento></seccion></diario></sumario></data></response>""",
            )
        return httpx.Response(200, content=xml)

    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        boe = BoeClient(client)
        assert scan_fiscal(database, boe, DAY, DAY, historical=True)
        revisions = set(database.archive.versions.glob("*.py"))
        assert scan_fiscal(database, boe, DAY, DAY, historical=True)
        assert set(database.archive.versions.glob("*.py")) == revisions
    assert calls == ["/datosabiertos/api/boe/sumario/20231228", "/diario_boe/xml.php"]
    assert database.official_xml(BOE_ID) == xml
    assert database.fiscal_scanned(DAY, DAY) == {DAY: True}
    assert DAY in database.scanned(DAY, DAY)


def test_operation_reservation_and_explicit_recovery(database: Database) -> None:
    coordinator = OperationCoordinator(database)
    first, second = uuid4().hex, uuid4().hex
    coordinator.request(first, "ingest", "test")
    coordinator.request(first, "ingest", "test")
    with pytest.raises(ValueError):
        coordinator.request(first, "backup", "test")
    coordinator.request(second, "deploy", "test")
    interruption = RuntimeError("interrupted")
    observed = None
    try:
        with coordinator.reserve(first) as active:
            assert active is not None
            active.heartbeat()
            with coordinator.reserve(second) as deferred:
                assert deferred is None
            assert not coordinator.recover(first, "failed")
            raise interruption
    except RuntimeError as error:
        observed = error
    assert observed is interruption

    with ExitStack() as stack, pytest.raises(OperationsNeedRecovery):
        stack.enter_context(coordinator.reserve(second))
    assert coordinator.recover(first, "failed")
    assert not coordinator.recover(first, "succeeded")

    with coordinator.reserve(second) as active:
        assert active is not None
    with coordinator.reserve(second) as duplicate:
        assert duplicate is None
    with database.engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT operation_id, state FROM turnix_operations WHERE operation_id IN (:a, :b)"
            ),
            {"a": first, "b": second},
        )
        states = {row.operation_id: row.state for row in rows}
    assert states == {first: "failed", second: "succeeded"}


def test_runtime_account_can_apply_boe_data_without_ddl(database: Database) -> None:
    url = os.getenv("TURNIX_RUNTIME_TEST_DB_URL")
    if url is None:
        pytest.skip("No disposable DML-only account configured.")
    assert make_url(url).database == database.engine.url.database
    with database.engine.begin() as writer:
        writer.execute(text("UPDATE turnix_schema SET schema_level = 8 WHERE id = 1"))
    runtime = Database(url, database.archive.path)
    try:
        assert runtime.schema_ready()
        with database.engine.begin() as writer:
            writer.execute(text("UPDATE turnix_schema SET minimum_runtime_level = 8 WHERE id = 1"))
        assert not runtime.schema_ready()
        with database.engine.begin() as writer:
            writer.execute(text("UPDATE turnix_schema SET minimum_runtime_level = 7 WHERE id = 1"))
        assert runtime.schema_ready()
        with runtime.engine.begin() as connection, pytest.raises(SQLAlchemyError):
            connection.execute(text("CREATE TABLE turnix_runtime_ddl_probe (id INT)"))
        day = date(2026, 12, 31)
        runtime.save_scan(day, has_diary=True, evidence=[])
        with runtime.engine.connect() as connection:
            assert (
                connection.scalar(
                    text("SELECT 1 FROM boe_scan_days WHERE publication_day = :day"), {"day": day}
                )
                == 1
            )
    finally:
        with database.engine.begin() as writer:
            writer.execute(
                text(
                    "UPDATE turnix_schema SET schema_level = 7, "
                    "minimum_runtime_level = 7 WHERE id = 1"
                )
            )
        runtime.engine.dispose()
