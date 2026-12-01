"""Checks for service boot and separation of database credentials."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from turnix.app import create_app
from turnix.config import Settings
from turnix.database import Database


def test_startup_keeps_liveness_when_schema_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected_migration(_: Database) -> None:
        pytest.fail("Serving HTTP must never apply a schema migration.")

    monkeypatch.setattr(Database, "initialize", unexpected_migration)
    monkeypatch.setattr(Database, "schema_ready", lambda _: False)
    settings = Settings("mysql+pymysql://unused@localhost/unused", auto_ingest=False)
    with TestClient(create_app(settings)) as client:
        assert client.get("/health/live").json() == {"status": "ok"}
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert response.json() == {"status": "unavailable"}


def test_migration_credentials_are_separate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("turnix.config.load_dotenv", lambda **_: None)
    for key in (
        "TURNIX_DATABASE_URL_FILE",
        "TURNIX_MIGRATION_DATABASE_URL",
        "TURNIX_MIGRATION_DATABASE_URL_FILE",
        "TURNIX_MIGRATION_DB_PASSWORD",
    ):
        monkeypatch.delenv(key, raising=False)

    password = tmp_path / "secret.txt"
    password.write_text("test-password-with-$\n", encoding="utf-8")
    monkeypatch.setenv("TURNIX_DATABASE_URL", "mysql+pymysql://runtime:runtime@db/test")
    monkeypatch.setenv("TURNIX_DB_HOST", "db")
    monkeypatch.setenv("TURNIX_DB_NAME", "test")
    monkeypatch.setenv("TURNIX_MIGRATION_DB_USER", "migration")
    monkeypatch.setenv("TURNIX_MIGRATION_DB_PASSWORD_FILE", str(password))
    assert make_url(Settings.from_environment().database_url).username == "runtime"
    settings = Settings.from_environment(migration=True)
    assert make_url(settings.database_url).username == "migration"
    assert make_url(settings.database_url).password == "test-password-with-$"
    assert "test-password" not in repr(settings)
