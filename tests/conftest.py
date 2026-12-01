import os
from datetime import date
from pathlib import Path

import pytest
from defusedxml.ElementTree import fromstring

from turnix.boe import BOE, Candidate, parse_publication
from turnix.database import Evidence


def pytest_sessionstart(session: pytest.Session) -> None:
    if os.getenv("TURNIX_REQUIRE_TEST_DATABASES") != "1":
        return
    required = ("TURNIX_TEST_DB_URL", "TURNIX_RUNTIME_TEST_DB_URL", "TURNIX_MIGRATION_DATABASE_URL")
    if missing := [key for key in required if not os.getenv(key)]:
        raise pytest.UsageError("Missing disposable test database settings: " + ", ".join(missing))


FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def evidence_2026() -> list[Evidence]:
    result = []
    for path in FIXTURES.glob("BOE-A-*.xml"):
        xml = path.read_bytes()
        root = fromstring(xml, forbid_dtd=True)
        title = root.findtext("metadatos/titulo")
        day = root.findtext("metadatos/fecha_publicacion")
        assert title and day
        day_date = date.fromisoformat(day)
        boe_id = path.stem
        candidate = Candidate(
            boe_id,
            title,
            day_date,
            f"{BOE}/diario_boe/txt.php?id={boe_id}",
            f"{BOE}/diario_boe/xml.php?id={boe_id}",
        )
        result.append(
            Evidence(
                parse_publication(candidate, xml),
                xml,
            )
        )
    return sorted(result, key=lambda item: item.publication.effective_from)
