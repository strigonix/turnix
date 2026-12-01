import argparse
import json
import logging
import sys
from datetime import date
from pathlib import Path
from typing import Literal, cast
from uuid import uuid4

import httpx
import uvicorn
from sqlalchemy.exc import SQLAlchemyError

from turnix.app import VERSION, create_app
from turnix.boc import scan_canary
from turnix.boe import BoeClient, backfill, ingest
from turnix.config import MIGRATIONS_DIR, Settings, today
from turnix.database import Database
from turnix.fiscal_ingest import ingest_fiscal, scan_fiscal
from turnix.fiscal_rules import catalog_differences
from turnix.migration_transfer import export_applied, import_applied, validate_archive
from turnix.migrations import MigrationArchive, MigrationError
from turnix.operations import OperationCoordinator
from turnix.schema_compatibility import RUNTIME_LEVEL


def main() -> int:
    parser = argparse.ArgumentParser(prog="turnix")
    parser.add_argument("--env-file", type=Path, help="Load settings from this environment file.")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--schema-level", action="version", version=str(RUNTIME_LEVEL))
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Start the HTTP service")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", default=8000, type=int)
    sync = commands.add_parser("sync-boe", help="Run a BOE ingestion pass")
    sync.add_argument("--scope", choices=("all", "tariffs", "fiscal"), default="all")
    history = commands.add_parser("backfill-boe", help="Scan BOE history from today backwards")
    history.add_argument("--since", type=date.fromisoformat, required=True, metavar="YYYY-MM-DD")
    history.add_argument("--until", type=date.fromisoformat, metavar="YYYY-MM-DD")
    history.add_argument("--scope", choices=("all", "tariffs", "fiscal"), default="all")
    history.add_argument("--rescan-fiscal", action="store_true")
    commands.add_parser("compare-fiscal", help="Compare XML-derived and seeded fiscal rules")
    commands.add_parser("migrate", help="Apply stored Alembic revisions with the migration account")
    recovery = commands.add_parser("recover-operation", help="Close a reconciled operation")
    recovery.add_argument("operation_id")
    recovery.add_argument("outcome", choices=("succeeded", "failed"))
    commands.add_parser("export-migrations", help="Write the committed BOE bundle to stdout")
    importer = commands.add_parser("import-migrations", help="Append a validated BOE bundle")
    importer.add_argument("bundle", help="Exported TAR path, or - to read stdin")
    importer.add_argument("--archive-dir", type=Path, default=MIGRATIONS_DIR)
    importer.add_argument(
        "--check", action="store_true", help="Validate without appending revisions"
    )
    validator = commands.add_parser("validate-migrations", help="Verify a local BOE chain")
    validator.add_argument("--archive-dir", type=Path, default=MIGRATIONS_DIR)
    commands.add_parser("openapi", help="Print the OpenAPI contract without a database connection")
    token = commands.add_parser("create-token", help="Provision an API token from a trusted shell")
    token.add_argument("--role", choices=("owner", "user"), required=True)
    token.add_argument("--label", required=True)
    args = parser.parse_args()

    if args.command == "openapi":
        settings = Settings("mysql+pymysql://unused@localhost/unused", auto_ingest=False)
        print(json.dumps(create_app(settings).openapi(), ensure_ascii=False, indent=2))
        return 0

    try:
        if args.command == "validate-migrations":
            print(validate_archive(args.archive_dir))
            return 0
        if args.command == "import-migrations":
            destination = MigrationArchive(args.archive_dir)
            if args.bundle == "-":
                revisions = import_applied(sys.stdin.buffer, destination, check=args.check)
            else:
                with Path(args.bundle).open("rb") as source:
                    revisions = import_applied(source, destination, check=args.check)
            verb = "Would append" if args.check else "Appended"
            print(f"{verb} {revisions} BOE revisions.")
            return 0
        settings = Settings.from_environment(
            migration=args.command == "migrate", env_file=args.env_file
        )
        if args.command == "export-migrations":
            if sys.stdout.isatty():
                raise RuntimeError("Redirect the migration archive to a file.")
            database = Database(settings.database_url, settings.migrations_dir)
            try:
                export_applied(database, sys.stdout.buffer)
            finally:
                database.engine.dispose()
            return 0
        if args.command == "serve":
            uvicorn.run(
                create_app(settings),
                host=args.host,
                port=args.port,
                access_log=False,
                proxy_headers=False,
            )
            return 0

        with_database(settings, args)
    except MigrationError as error:
        print(str(error), file=sys.stderr)
        return 1
    except KeyError, ValueError, SQLAlchemyError, RuntimeError, OSError:
        print(
            "Turnix could not complete the command. Check configuration, DB and migration storage.",
            file=sys.stderr,
        )
        return 1
    return 0


def with_database(settings: Settings, args: argparse.Namespace) -> None:
    db = Database(settings.database_url, settings.migrations_dir)
    try:
        if args.command == "migrate":
            db.initialize()
            print("Stored Alembic revisions applied.")
            return
        db.require_schema()
        if args.command == "recover-operation":
            recovered = OperationCoordinator(db).recover(args.operation_id, args.outcome)
            if not recovered:
                raise RuntimeError("The operation cannot be recovered.")
            print("Operation recovery recorded.")
            return
        if args.command == "compare-fiscal":
            differences = catalog_differences(db.seeded_fiscal_catalog(), db.fiscal_publications())
            print(json.dumps(differences, ensure_ascii=False, indent=2))
            return
        if args.command == "create-token":
            if not args.label.strip() or len(args.label) > 100:
                raise ValueError("Token label must contain 1–100 characters.")
            if not sys.stdout.isatty():
                raise RuntimeError("Use a private terminal to receive the token.")
            print(db.create_token(args.label, cast(Literal["owner", "user"], args.role)))
            return

        coordinator = OperationCoordinator(db)
        operation_id = uuid4().hex
        coordinator.request(operation_id, "ingest", "cli")
        try:
            with coordinator.reserve(operation_id, timeout=5) as reservation:
                if reservation is not None:
                    reservation.successful = synchronize(db, args)
        finally:
            coordinator.expire(operation_id)
        if reservation is None:
            print("BOE synchronization deferred because an operation is active.", file=sys.stderr)
            raise SystemExit(1)
        if not reservation.successful:
            print(
                "BOE synchronization did not finish. Inspect the failure records.", file=sys.stderr
            )
            raise SystemExit(1)
        if args.command == "backfill-boe":
            print(f"BOE backfill complete through {args.since}.")
        else:
            print("BOE synchronization complete.")
    finally:
        db.engine.dispose()


def synchronize(db: Database, args: argparse.Namespace) -> bool:
    history = args.command == "backfill-boe"
    if history:
        logging.basicConfig(level=logging.INFO, format="%(message)s")
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("alembic").setLevel(logging.WARNING)
    with httpx.Client(timeout=15, headers={"User-Agent": f"Turnix/{VERSION}"}) as client:
        boe = BoeClient(client)
        day = args.until or today() if history else today()
        if day > today() or (history and args.until and args.scope != "fiscal"):
            raise ValueError("A custom end date is supported only for fiscal backfill.")
        tariffs_ok = fiscal_ok = True
        if args.scope != "fiscal":
            tariffs_ok = backfill(db, boe, args.since, day) if history else ingest(db, boe, day)
        if args.scope != "tariffs":
            fiscal_ok = (
                scan_fiscal(db, boe, args.since, day, historical=True, rescan=args.rescan_fiscal)
                if history
                else ingest_fiscal(db, boe, day)
            )
            if history:
                fiscal_ok = (
                    scan_canary(
                        db,
                        client,
                        day,
                        rescan_since=args.since if args.rescan_fiscal else None,
                    )
                    and fiscal_ok
                )
        return tariffs_ok and fiscal_ok
