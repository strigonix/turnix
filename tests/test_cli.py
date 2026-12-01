import argparse
import json
import sys
from datetime import date
from pathlib import Path
from unittest.mock import ANY, Mock

import pytest
import uvicorn

from turnix import cli
from turnix.app import VERSION, create_app
from turnix.config import MIGRATIONS_DIR, Settings
from turnix.database import Database
from turnix.migration_transfer import validate_archive


def test_openapi_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["turnix", "openapi"])
    assert cli.main() == 0
    contract = json.loads(capsys.readouterr().out)
    assert contract["info"]["version"] == VERSION
    assert "/api/v1/prices/current" in contract["paths"]


def test_validate_published_archive(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["turnix", "validate-migrations"])
    assert cli.main() == 0
    assert capsys.readouterr().out.strip() == validate_archive(MIGRATIONS_DIR)


def test_import_missing_bundle_does_not_expose_path(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    bundle = tmp_path / "missing.tar"
    monkeypatch.setattr(sys, "argv", ["turnix", "import-migrations", str(bundle)])
    assert cli.main() == 1
    error = capsys.readouterr().err
    assert "Check configuration, DB and migration storage" in error
    assert str(bundle) not in error


def test_serve_starts_on_requested_address_without_proxy_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings("mysql+pymysql://unused@localhost/unused", auto_ingest=False)
    monkeypatch.setattr(sys, "argv", ["turnix", "serve", "--host", "0.0.0.0", "--port", "9090"])
    load = Mock(return_value=settings)
    monkeypatch.setattr(Settings, "from_environment", load)
    run = Mock()
    monkeypatch.setattr(uvicorn, "run", run)

    assert cli.main() == 0
    load.assert_called_once_with(migration=False, env_file=None)
    assert run.call_args.args[0].title == create_app(settings).title
    assert run.call_args.kwargs == {
        "host": "0.0.0.0",
        "port": 9090,
        "access_log": False,
        "proxy_headers": False,
    }


@pytest.mark.parametrize(
    ("command", "scope"),
    [("sync-boe", "all"), ("sync-boe", "tariffs"), ("backfill-boe", "fiscal")],
)
def test_sync_routes_to_the_requested_sources(
    monkeypatch: pytest.MonkeyPatch, command: str, scope: str
) -> None:
    day = date(2026, 11, 24)
    since = date(2025, 1, 1)
    monkeypatch.setattr(cli, "today", lambda: day)
    functions = {
        key: Mock(return_value=True)
        for key in ("ingest", "ingest_fiscal", "backfill", "scan_fiscal", "scan_canary")
    }
    for key, function in functions.items():
        monkeypatch.setattr(cli, key, function)
    db = Mock(spec=Database)
    args = argparse.Namespace(
        command=command, scope=scope, since=since, until=None, rescan_fiscal=True
    )

    assert cli.synchronize(db, args)
    expected = {
        ("sync-boe", "all"): {"ingest", "ingest_fiscal"},
        ("sync-boe", "tariffs"): {"ingest"},
        ("backfill-boe", "fiscal"): {"scan_fiscal", "scan_canary"},
    }
    assert {key for key, function in functions.items() if function.called} == expected[
        (command, scope)
    ]
    if command == "backfill-boe":
        functions["scan_fiscal"].assert_called_once_with(
            db, ANY, since, day, historical=True, rescan=True
        )
        assert functions["scan_canary"].call_args.kwargs == {"rescan_since": since}
