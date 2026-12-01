"""Regression coverage for appending the public BOE data chain."""

import gzip
import json
import tarfile
from io import BytesIO
from pathlib import Path

import pytest

from turnix.migration_transfer import import_applied, validate_archive
from turnix.migrations import MigrationArchive, MigrationError, encode_payload


def _bundle(source: MigrationArchive, head: str, *, extra: bool = False) -> BytesIO:
    output = BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        manifest = json.dumps({"format": 1, "applied_head": head}).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size = len(manifest)
        archive.addfile(info, BytesIO(manifest))
        for subdir in (source.versions, source.payloads):
            for file in subdir.iterdir():
                archive.add(file, arcname=file.relative_to(source.path).as_posix())
        if extra:
            info = tarfile.TarInfo("local-notes.txt")
            info.size = 1
            archive.addfile(info, BytesIO(b"x"))
    output.seek(0)
    return output


def test_import_appends_only_the_missing_suffix(tmp_path: Path) -> None:
    upstream = MigrationArchive(tmp_path / "upstream")
    local = MigrationArchive(tmp_path / "local")
    with upstream.lock(), local.lock():
        base = upstream.write_revision("0000_boe", encode_payload([], [], None))
        assert base == local.write_revision("0000_boe", encode_payload([], [], None))
        latest = upstream.write_revision(base, encode_payload([], [], None))
    original = (local.versions / f"{base}.py").read_bytes()
    assert import_applied(_bundle(upstream, latest), local, check=True) == 1
    assert validate_archive(local.path) == base
    assert import_applied(_bundle(upstream, latest), local) == 1
    assert validate_archive(local.path) == latest
    assert import_applied(_bundle(upstream, latest), local) == 0
    assert (local.versions / f"{base}.py").read_bytes() == original


@pytest.mark.parametrize("reason", ["unexpected", "checksum", "wrapper", "diverged", "head"])
def test_import_rejects_invalid_bundles_before_writing(tmp_path: Path, reason: str) -> None:
    upstream = MigrationArchive(tmp_path / "upstream")
    local = MigrationArchive(tmp_path / "local")
    with upstream.lock(), local.lock():
        latest = upstream.write_revision("0000_boe", encode_payload([], [], None))
        if reason == "checksum":
            (upstream.payloads / f"{latest}.json.gz").write_bytes(
                gzip.compress(encode_payload([], [], None) + b" ", mtime=0)
            )
        if reason == "wrapper":
            (upstream.versions / f"{latest}.py").write_bytes(
                (upstream.versions / f"{latest}.py").read_bytes() + b"\n# Unexpected change\n"
            )
        if reason == "diverged":
            local.write_revision(
                "0000_boe",
                json.dumps(
                    {"scans": [], "publications": [], "complete_through": "2023-01-01"}
                ).encode(),
            )
    before = {path.name: path.read_bytes() for path in local.versions.iterdir()}
    with pytest.raises(MigrationError):
        import_applied(
            _bundle(
                upstream, "0000_boe" if reason == "head" else latest, extra=reason == "unexpected"
            ),
            local,
        )
    assert {path.name: path.read_bytes() for path in local.versions.iterdir()} == before
