import json
import tomllib
from datetime import date
from importlib.metadata import version
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from turnix.app import create_app
from turnix.config import Settings
from turnix.database import Access, Database, Evidence
from turnix.taxes import FISCAL_CATALOG


def test_openapi_snapshot_and_protected_routes() -> None:
    app = create_app(Settings("mysql+pymysql://unused@localhost/unused", auto_ingest=False))
    contract = app.openapi()
    root = Path(__file__).parents[1]
    with (root / "pyproject.toml").open("rb") as manifest:
        expected_version = tomllib.load(manifest)["project"]["version"]
    assert version("turnix") == expected_version, "Run uv sync --locked to update Turnix."
    assert contract["info"]["version"] == expected_version
    assert contract == json.loads((root / "openapi.json").read_text(encoding="utf-8"))
    for path in ("/api/v1/prices/current", "/api/v1/prices/history"):
        operation = contract["paths"][path]["get"]
        assert operation["security"] == [{"ApiToken": []}]
        assert set(operation["responses"]) == {"200", "401", "422", "429", "503"}


def test_liveness_and_missing_credentials_need_no_db() -> None:
    app = create_app(Settings("mysql+pymysql://unused@localhost/unused", auto_ingest=False))
    client = TestClient(app)
    assert client.get("/health/live").json() == {"status": "ok"}
    response = client.get("/api/v1/prices/current?province_code=47&tax_use=general")
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json()["detail"]["code"] == "invalid_token"
    assert "access-control-allow-origin" not in response.headers


def test_current_keeps_expired_tariffs_until_a_successor_starts(
    evidence_2026: list[Evidence], monkeypatch: pytest.MonkeyPatch
) -> None:
    day = date(2026, 10, 8)
    expiry = date(2026, 10, 10)
    successor_start = date(2026, 10, 16)
    current = evidence_2026[-1].publication.model_copy(update={"effective_until": expiry})
    successor = current.model_copy(
        update={
            "effective_from": successor_start,
            "effective_until": None,
            "source": current.source.model_copy(update={"boe_id": "BOE-A-2026-99999"}),
        }
    )
    publications = [current]
    monkeypatch.setattr("turnix.app.today", lambda: day)
    monkeypatch.setattr(Database, "complete_through", lambda _: date(2026, 10, 8))
    monkeypatch.setattr(Database, "fiscal_catalog", lambda _: FISCAL_CATALOG)
    monkeypatch.setattr(Database, "publications", lambda _: publications)
    monkeypatch.setattr(Database, "authorize", lambda *_: Access(True))
    app = create_app(Settings("mysql+pymysql://unused@localhost/unused", auto_ingest=False))
    client = TestClient(app, headers={"Authorization": "Bearer test"})
    path = "/api/v1/prices/current?province_code=47&tax_use=general"

    response = client.get(path)
    assert response.status_code == 200
    original = response.json()
    assert original["validity_status"] == "within_validity"
    assert len(original["prices"]) == 3
    assert all(price["valid_until"] == expiry.isoformat() for price in original["prices"])

    for day in (expiry, date(2026, 10, 14)):
        response = client.get(path)
        assert response.status_code == 200
        assert response.json() == original | {
            "as_of": day.isoformat(),
            "validity_status": "expired",
        }

    publications.append(successor)
    assert client.get(path).json()["prices"] == original["prices"]
    day = successor_start
    replacement = client.get(path).json()
    assert replacement["validity_status"] == "within_validity"
    assert replacement["prices"][0]["source"]["boe_id"] == successor.source.boe_id
    day = date(2027, 1, 1)
    assert client.get(path).json()["validity_status"] == "open_ended"

    day = date(2026, 9, 30)
    assert client.get(path).status_code == 503


def test_history_accepts_a_full_range_from_july_2008(
    evidence_2026: list[Evidence], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Database, "complete_through", lambda _: date(2026, 11, 29))
    monkeypatch.setattr(Database, "fiscal_catalog", lambda _: FISCAL_CATALOG)
    monkeypatch.setattr(Database, "publications", lambda _: [e.publication for e in evidence_2026])
    monkeypatch.setattr(Database, "authorize", lambda *_: Access(True))
    app = create_app(Settings("mysql+pymysql://unused@localhost/unused", auto_ingest=False))
    client = TestClient(app, headers={"Authorization": "Bearer test"})
    path = "/api/v1/prices/history"
    profile = {"province_code": "47", "tax_use": "general"}
    dates = {"from_date": "2008-07-01", "to_date": "2026-11-29"}

    response = client.get(path, params=profile | dates | {"page_size": "1"})
    assert response.status_code == 200
    assert response.json()["from_date"] == dates["from_date"]
    assert response.json()["next_page"] == 2

    for invalid in ({"from_date": "2008-06-30"}, {"to_date": "2008-06-30"}):
        response = client.get(path, params=profile | dates | invalid)
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "invalid_date_range"
