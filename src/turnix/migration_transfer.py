"""Transfer the committed BOE chain without opening a dump or executing imported code."""

import gzip
import json
import re
import shutil
import tarfile
import zlib
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from typing import TYPE_CHECKING, BinaryIO

from sqlalchemy import text

from turnix.migrations import (
    MigrationArchive,
    MigrationError,
    atomic_write,
    revision_digest,
    revision_source,
)

if TYPE_CHECKING:
    from turnix.database import Database

BASE = "0000_boe"
MANIFEST = "manifest.json"
REVISION = re.compile(r"[0-9a-f]{32}")
PARENT = re.compile(rb"^down_revision = '(0000_boe|[0-9a-f]{32})'$", re.MULTILINE)
MEMBER = re.compile(r"(versions/[0-9a-f]{32}\.py|payloads/[0-9a-f]{32}\.json\.gz)")
MAX_DATA = 128 * 1024 * 1024
MAX_BUNDLE = 1024 * 1024 * 1024
MAX_MEMBERS = 100_001
MAX_METADATA = 4096
TARIFF_KEYS = {"scans", "publications", "complete_through"}
FISCAL_KEYS = {"fiscal_scans", "fiscal_publications", "fiscal_reviews"}


def _regular_file(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def _read_file(path: Path, limit: int) -> bytes:
    if not _regular_file(path) or path.stat().st_size > limit:
        raise MigrationError("A revision or its payload is missing or invalid.")
    with path.open("rb") as source:
        data = source.read(limit + 1)
    if len(data) > limit:
        raise MigrationError("A revision file exceeds the transfer limit.")
    return data


def _paths(directory: Path, revision: str) -> tuple[Path, Path]:
    return (
        directory / "versions" / f"{revision}.py",
        directory / "payloads" / f"{revision}.json.gz",
    )


def _read_revision(directory: Path, revision: str) -> tuple[str, bytes, bytes]:
    if not REVISION.fullmatch(revision):
        raise MigrationError("Invalid BOE revision identifier.")
    script_path, payload_path = _paths(directory, revision)
    wrapper = _read_file(script_path, MAX_METADATA)
    parent_match = PARENT.search(wrapper)
    if parent_match is None:
        raise MigrationError("A BOE revision has no valid parent.")
    parent = parent_match[1].decode("ascii")
    compressed = _read_file(payload_path, MAX_DATA)
    try:
        with gzip.GzipFile(fileobj=BytesIO(compressed)) as source:
            payload = source.read(MAX_DATA + 1)
        if len(payload) > MAX_DATA:
            raise MigrationError("A decompressed BOE payload exceeds the transfer limit.")
        body = json.loads(payload)
    except (OSError, EOFError, ValueError, zlib.error, RecursionError) as error:
        raise MigrationError("A BOE payload is not valid compressed JSON.") from error
    if not isinstance(body, dict) or set(body) not in (
        TARIFF_KEYS,
        FISCAL_KEYS,
        FISCAL_KEYS | {"boc_issues"},
    ):
        raise MigrationError("A payload falls outside the public BOE data format.")
    digest = revision_digest(parent, payload)
    if digest[:32] != revision or wrapper != revision_source(revision, parent, digest):
        raise MigrationError("A BOE revision does not match its checksum or canonical wrapper.")
    return parent, wrapper, compressed


def _from_head(head: str, parent_of: Callable[[str], str], maximum: int) -> list[str]:
    path: list[str] = []
    visited: set[str] = set()
    while head != BASE:
        if head in visited or len(path) >= maximum or not REVISION.fullmatch(head):
            raise MigrationError("Invalid or cyclic BOE revision chain.")
        visited.add(head)
        path.append(head)
        head = parent_of(head)
    path.reverse()
    return path


def _check_directories(directory: Path) -> None:
    if any((directory / name).is_symlink() for name in ("versions", "payloads")):
        raise MigrationError("Revision directories must not be symbolic links.")


def _files(directory: Path) -> tuple[set[str], set[str]]:
    _check_directories(directory)
    scripts = {path.stem for path in (directory / "versions").glob("*.py")}
    payloads = {
        path.name.removesuffix(".json.gz") for path in (directory / "payloads").glob("*.json.gz")
    }
    if any(not REVISION.fullmatch(item) for item in scripts | payloads):
        raise MigrationError("Invalid revision filename.")
    return scripts, payloads


def _local_chain(directory: Path) -> tuple[list[str], set[str]]:
    scripts, payloads = _files(directory)
    parents = {revision: _read_revision(directory, revision)[0] for revision in scripts}
    heads = scripts.difference(parents.values())
    if not scripts:
        return [], payloads
    if len(heads) != 1:
        raise MigrationError("The checkout does not contain a single BOE chain.")
    chain = _from_head(next(iter(heads)), lambda item: parents.get(item, ""), len(scripts))
    if len(chain) != len(scripts):
        raise MigrationError("The checkout contains disconnected BOE revisions.")
    return chain, payloads - scripts


def validate_archive(directory: Path) -> str:
    """Check all published revisions before CI replays them."""
    chain, orphans = _local_chain(directory)
    if orphans:
        raise MigrationError("The checkout contains an unpaired BOE payload.")
    return chain[-1] if chain else BASE


def _add_member(bundle: tarfile.TarFile, name: str, content: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(content)
    bundle.addfile(info, BytesIO(content))


def export_applied(database: Database, output: BinaryIO) -> None:
    """Export a stable snapshot ending at the revision committed in MariaDB."""
    with TemporaryFile() as snapshot:
        directory = database.archive.path
        _check_directories(directory)
        with database.migration_connection() as connection:
            head = connection.execute(
                text("SELECT version_num FROM alembic_version_boe")
            ).scalar_one_or_none()
            if not isinstance(head, str):
                raise MigrationError("MariaDB has no committed BOE revision.")
            chain = _from_head(
                head, lambda item: _read_revision(directory, item)[0], (MAX_MEMBERS - 1) // 2
            )
            with tarfile.open(fileobj=snapshot, mode="w|") as bundle:
                manifest = json.dumps({"format": 1, "applied_head": head}, sort_keys=True).encode()
                _add_member(bundle, MANIFEST, manifest)
                total = len(manifest)
                for revision in chain:
                    script, payload = _paths(directory, revision)
                    for path, limit in ((script, MAX_METADATA), (payload, MAX_DATA)):
                        content = _read_file(path, limit)
                        total += len(content)
                        if total > MAX_BUNDLE:
                            raise MigrationError("The BOE bundle exceeds the transfer limits.")
                        _add_member(bundle, path.relative_to(directory).as_posix(), content)
        snapshot.seek(0)
        shutil.copyfileobj(snapshot, output)


def _stage_bundle(source: BinaryIO, directory: Path) -> str:
    seen: set[str] = set()
    total = 0
    try:
        with tarfile.open(fileobj=source, mode="r|") as bundle:
            for member in bundle:
                name = member.name
                if (
                    not member.isfile()
                    or name in seen
                    or (name != MANIFEST and not MEMBER.fullmatch(name))
                ):
                    raise MigrationError("Unexpected or duplicate entry in the BOE bundle.")
                limit = MAX_DATA if name.startswith("payloads/") else MAX_METADATA
                total += member.size
                if not 0 < member.size <= limit or total > MAX_BUNDLE or len(seen) >= MAX_MEMBERS:
                    raise MigrationError("The BOE bundle exceeds the transfer limits.")
                seen.add(name)
                with (directory / name).open("wb") as target:
                    item = bundle.extractfile(member)
                    if item is None:
                        raise MigrationError("A BOE bundle entry cannot be read.")
                    with item:
                        shutil.copyfileobj(item, target)
        manifest = json.loads(_read_file(directory / MANIFEST, MAX_METADATA))
    except (tarfile.TarError, EOFError, ValueError, RecursionError) as error:
        raise MigrationError("The BOE bundle or its manifest is invalid.") from error
    if (
        not isinstance(manifest, dict)
        or set(manifest) != {"format", "applied_head"}
        or manifest["format"] != 1
        or not isinstance(head := manifest["applied_head"], str)
    ):
        raise MigrationError("Unsupported BOE bundle manifest.")
    return head


def import_applied(source: BinaryIO, archive: MigrationArchive, *, check: bool = False) -> int:
    """Validate a bundle, then append only the extension of the local BOE chain."""
    with TemporaryDirectory(prefix="turnix-boe-import-") as directory:
        staged = Path(directory)
        (staged / "versions").mkdir()
        (staged / "payloads").mkdir()
        head = _stage_bundle(source, staged)
        chain, orphans = _local_chain(staged)
        if orphans or head != (chain[-1] if chain else BASE):
            raise MigrationError("The bundle does not match the declared committed head.")

        _check_directories(archive.path)
        with archive.lock():
            local, unpaired = _local_chain(archive.path)
            if chain[: len(local)] != local or len(chain) < len(local):
                raise MigrationError(
                    "The checkout is ahead of the bundle or has a different BOE chain."
                )
            missing = chain[len(local) :]
            if not unpaired <= set(missing):
                raise MigrationError("The checkout contains an unrelated unpaired payload.")
            for revision in [*local, *sorted(unpaired)]:
                for existing, incoming in zip(
                    _paths(archive.path, revision), _paths(staged, revision), strict=True
                ):
                    if existing.is_symlink() or (
                        existing.exists()
                        and _read_file(existing, MAX_DATA) != _read_file(incoming, MAX_DATA)
                    ):
                        raise MigrationError("The bundle would change an existing revision file.")
            if check:
                return len(missing)

            for revision in missing:
                script, payload = _paths(archive.path, revision)
                staged_script, staged_payload = _paths(staged, revision)
                if script.is_symlink() or payload.is_symlink():
                    raise MigrationError("A destination revision path is a symbolic link.")
                if not payload.exists():
                    atomic_write(payload, _read_file(staged_payload, MAX_DATA))
                atomic_write(script, _read_file(staged_script, MAX_METADATA))
            return len(missing)
