import base64
import fcntl
import gzip
import hashlib
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util.exc import CommandError
from sqlalchemy import text
from sqlalchemy.dialects.mysql import insert as mysql_insert

from turnix.fiscal_rules import FiscalPublication
from turnix.fiscal_storage import (
    FiscalEvidence,
    FiscalReview,
    regional_scans,
    save_document,
    save_scan,
)
from turnix.models import Publication

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection

    from turnix.database import Scan

ROOT = Path(__file__).with_name("alembic")
BOE_VERSION_TABLE = "alembic_version_boe"


class MigrationError(RuntimeError):
    pass


class MigrationArchive:
    def __init__(self, path: Path) -> None:
        self.path = path.resolve()
        self.versions = self.path / "versions"
        self.payloads = self.path / "payloads"
        self.schema_config = migration_config("alembic_version", ROOT / "versions")
        self.config = migration_config(BOE_VERSION_TABLE, ROOT / "boe", self.versions)

    @contextmanager
    def lock(self) -> Iterator[None]:
        self.versions.mkdir(parents=True, exist_ok=True)
        self.payloads.mkdir(exist_ok=True)
        with (self.path / ".lock").open("a+b") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield

    def _upgrade(self, conn: Connection, target: str) -> None:
        run_upgrade(self.config, conn, target)

    def initialize(self, conn: Connection) -> None:
        with conn.begin():
            run_upgrade(self.schema_config, conn, "head")
        with conn.begin():
            self._upgrade(conn, "head")

    def upgrade(self, conn: Connection) -> None:
        with conn.begin():
            if conn.scalar(text("SELECT version_num FROM alembic_version_boe")) is None:
                raise MigrationError("Initialize the BOE archive with turnix migrate.")
            self._upgrade(conn, "head")

    def add(
        self,
        conn: Connection,
        scans: list[Scan],
        complete_through: date | None = None,
    ) -> None:
        if not scans and complete_through is None:
            return
        payload = encode_payload(
            [(scan.day, scan.has_diary) for scan in scans],
            [(item.publication, item.xml) for scan in scans for item in scan.evidence],
            complete_through,
        )
        self.add_payload(conn, payload)

    def add_fiscal(
        self,
        conn: Connection,
        scans: list[tuple[date, bool]],
        evidence: list[FiscalEvidence],
        reviews: list[FiscalReview],
        boc_issues: list[str],
    ) -> None:
        if scans or evidence or reviews or boc_issues:
            self.add_payload(conn, encode_fiscal_payload(scans, evidence, reviews, boc_issues))

    def add_payload(self, conn: Connection, payload: bytes) -> None:
        parent = ScriptDirectory.from_config(self.config).get_current_head()
        assert parent is not None
        # Reject deterministic data conflicts before putting a revision in the archive.
        with conn.begin_nested() as validation:
            apply_payload(conn, payload)
            validation.rollback()

        revision = self.write_revision(parent, payload)
        # A durable revision can be replayed if the database transaction fails.
        self._upgrade(conn, revision)

    def write_revision(self, parent: str, payload: bytes) -> str:
        digest = revision_digest(parent, payload)
        revision = digest[:32]
        atomic_write(self.payloads / f"{revision}.json.gz", gzip.compress(payload, mtime=0))
        atomic_write(self.versions / f"{revision}.py", revision_source(revision, parent, digest))
        return revision


def revision_digest(parent: str, payload: bytes) -> str:
    """Return the digest that binds the BOE data to its parent revision."""
    return hashlib.sha256(parent.encode() + b"\0" + payload).hexdigest()


def revision_source(revision: str, parent: str, digest: str) -> bytes:
    """Render the canonical wrapper used to replay a BOE data revision."""
    return f"""from pathlib import Path

from alembic import op

from turnix.migrations import apply_revision

revision = {revision!r}
down_revision = {parent!r}


def upgrade() -> None:
    archive = Path(__file__).resolve().parent.parent
    apply_revision(op.get_bind(), archive, revision, down_revision, {digest!r})


def downgrade() -> None:
    raise RuntimeError("Restore the database from a backup to roll back tariff history.")
""".encode()


def migration_config(version_table: str, *paths: Path) -> Config:
    config = Config()
    config.attributes["version_table"] = version_table
    config.set_main_option("script_location", str(ROOT).replace("%", "%%"))
    config.set_main_option("path_separator", "os")
    config.set_main_option("version_locations", os.pathsep.join(map(str, paths)).replace("%", "%%"))
    return config


def run_upgrade(config: Config, conn: Connection, target: str) -> None:
    config.attributes["connection"] = conn
    try:
        command.upgrade(config, target)
    except CommandError as error:
        raise MigrationError(
            "Cannot apply the revision chain. Check the persistent migration archive."
        ) from error
    finally:
        del config.attributes["connection"]


def atomic_write(path: Path, data: bytes) -> None:
    with NamedTemporaryFile(dir=path.parent, prefix=".pending-", delete=False) as handle:
        pending = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
            pending.replace(path)
            descriptor = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        finally:
            pending.unlink(missing_ok=True)


def apply_revision(
    conn: Connection, archive: Path, revision: str, parent: str, digest: str
) -> None:
    payload = gzip.decompress((archive / "payloads" / f"{revision}.json.gz").read_bytes())
    if revision_digest(parent, payload) != digest:
        raise MigrationError("The migration data does not match its checksum.")
    apply_payload(conn, payload)


def encode_payload(
    scans: list[tuple[date, bool]],
    evidence: list[tuple[Publication, bytes]],
    complete_through: date | None,
) -> bytes:
    return json.dumps(
        {
            "scans": [[day.isoformat(), has_diary] for day, has_diary in scans],
            "publications": [
                [publication.model_dump(mode="json"), base64.b64encode(xml).decode("ascii")]
                for publication, xml in evidence
            ],
            "complete_through": complete_through.isoformat() if complete_through else None,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


def apply_payload(conn: Connection, payload: bytes) -> None:
    from turnix.database import Database, Evidence, Scan

    data = json.loads(payload)
    for publication, raw in data.get("fiscal_publications", []):
        save_document(
            conn,
            FiscalEvidence(
                FiscalPublication.model_validate(publication), base64.b64decode(raw, validate=True)
            ),
        )
    for issue in data.get("boc_issues", []):
        entry = mysql_insert(regional_scans).values(issue=issue)
        conn.execute(entry.on_duplicate_key_update(issue=entry.inserted.issue))
    for review in data.get("fiscal_reviews", []):
        Database._save_fiscal_review(conn, FiscalReview.model_validate(review))
    for day, has_diary in data.get("fiscal_scans", []):
        save_scan(conn, date.fromisoformat(day), has_diary)
    for publication, xml in data.get("publications", []):
        Database._save_document(
            conn,
            Evidence(Publication.model_validate(publication), base64.b64decode(xml, validate=True)),
        )
    if data.get("publications"):
        Database._refresh_tariff_periods(conn)
    for day, has_diary in data.get("scans", []):
        Database._save_scan(conn, Scan(date.fromisoformat(day), has_diary, []))
    if data.get("complete_through") is not None:
        Database._complete_sync(conn, date.fromisoformat(data["complete_through"]))


def encode_fiscal_payload(
    scans: list[tuple[date, bool]],
    evidence: list[FiscalEvidence],
    reviews: list[FiscalReview],
    boc_issues: list[str],
) -> bytes:
    return json.dumps(
        {
            "boc_issues": boc_issues,
            "fiscal_reviews": [item.model_dump(mode="json") for item in reviews],
            "fiscal_scans": [[day.isoformat(), has_diary] for day, has_diary in scans],
            "fiscal_publications": [
                [item.publication.model_dump(mode="json"), base64.b64encode(item.document).decode()]
                for item in evidence
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
