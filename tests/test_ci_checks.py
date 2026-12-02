import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def run_check(script: str, *args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def git(cwd: Path, *args: str, data: str = "") -> str:
    return subprocess.check_output(
        ["git", *args], cwd=cwd, input=data, text=True, stderr=subprocess.PIPE
    ).strip()


@pytest.mark.parametrize(
    ("base_version", "candidate", "result"),
    [
        (None, "0.7.0", ""),
        (None, "0.7.1", "first release on an empty base"),
        ("0.7.0", "0.7.0", "Bump the release version"),
        ("0.7.0", "0.7.1", ""),
        ("missing", "0.7.0", "nonempty base must declare its version"),
    ],
)
def test_release_against_git_tree(
    tmp_path: Path, base_version: str | None, candidate: str, result: str
) -> None:
    git(tmp_path, "init", "-q")
    if base_version is None:
        base_tree = git(tmp_path, "mktree")
    else:
        blob = git(
            tmp_path,
            "hash-object",
            "-w",
            "--stdin",
            data=f'[project]\nversion = "{base_version}"\n',
        )
        file_name = "README.md" if base_version == "missing" else "pyproject.toml"
        base_tree = git(tmp_path, "mktree", data=f"100644 blob {blob}\t{file_name}\n")
    (tmp_path / "pyproject.toml").write_text(f'[project]\nversion = "{candidate}"\n')
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "package.json").write_text(json.dumps({"version": candidate}))
    (frontend / "package-lock.json").write_text(
        json.dumps({"version": candidate, "packages": {"": {"version": candidate}}})
    )
    (tmp_path / "openapi.json").write_text(json.dumps({"info": {"version": candidate}}))

    checked = run_check("check_release.py", "--base", base_tree, cwd=tmp_path)
    assert checked.returncode == bool(result)
    if result:
        assert result in checked.stderr


def test_release_rejects_stale_openapi_without_base(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.7.2"\n')
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "package.json").write_text('{"version":"0.7.2"}')
    (frontend / "package-lock.json").write_text(
        '{"version":"0.7.2","packages":{"":{"version":"0.7.2"}}}'
    )
    (tmp_path / "openapi.json").write_text('{"info":{"version":"0.7.1"}}')

    checked = run_check("check_release.py", cwd=tmp_path)
    assert checked.returncode == 1
    assert "openapi.json declares 0.7.1, but pyproject.toml declares 0.7.2" in checked.stderr


@pytest.mark.parametrize(
    ("counts", "expected"),
    [
        (None, 1),
        ((0, 0), 1),
        ((799, 1000), 1),
        ((80, 100), 0),
        ((81, 100), 0),
    ],
)
def test_line_coverage_floor(tmp_path: Path, counts: tuple[int, int] | None, expected: int) -> None:
    report = tmp_path / "coverage.xml"
    if counts is not None:
        covered, total = counts
        report.write_text(f'<coverage lines-covered="{covered}" lines-valid="{total}"/>')
    assert run_check("check_coverage.py", str(report), cwd=tmp_path).returncode == expected
