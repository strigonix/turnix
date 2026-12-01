"""Validate the Turnix version in local package manifests before publishing."""

import argparse
import json
import re
import subprocess
import tomllib
from datetime import date
from pathlib import Path

INITIAL_RELEASE = "0.7.0"


def version_tuple(version: str) -> tuple[int, ...]:
    if not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", version):
        raise ValueError(f"{version!r} is not a stable SemVer MAJOR.MINOR.PATCH version.")
    return tuple(map(int, version.split(".")))


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True)


def check_changelog(version: str, finalize_on: date | None) -> None:
    path = Path("CHANGELOG.md")
    contents = path.read_text(encoding="utf-8")
    headings = re.findall(r"^## (.+)$", contents, re.MULTILINE)
    if not headings:
        raise ValueError("The changelog must start with an entry for the current version.")
    if finalize_on is not None and headings[0] == f"{version} (unreleased)":
        path.write_text(
            contents.replace(
                f"## {version} (unreleased)\n", f"## {version} — {finalize_on.isoformat()}\n", 1
            ),
            encoding="utf-8",
        )
        return
    heading = re.fullmatch(rf"{re.escape(version)} — (\d{{4}}-\d{{2}}-\d{{2}})", headings[0])
    if heading is None:
        raise ValueError(
            "Finalize the current changelog entry before merging to main: "
            "python3 scripts/check_release.py --finalize-changelog YYYY-MM-DD"
        )
    date.fromisoformat(heading[1])


def check_release(base: str) -> None:
    version = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
    current = version_tuple(version)
    package = json.loads(Path("frontend/package.json").read_text())
    lock = json.loads(Path("frontend/package-lock.json").read_text())
    if {package["version"], lock["version"], lock["packages"][""]["version"]} != {version}:
        raise ValueError("The Python package and frontend manifests must have the same version.")
    if not base:
        return
    if not git("ls-tree", "--name-only", base):
        if version != INITIAL_RELEASE:
            raise ValueError(f"The first release on an empty base must be {INITIAL_RELEASE}.")
    else:
        if not git("ls-tree", "--name-only", base, "--", "pyproject.toml"):
            raise ValueError("The nonempty base must declare its version in pyproject.toml.")
        previous = tomllib.loads(git("show", f"{base}:pyproject.toml"))["project"]["version"]
        if current <= version_tuple(previous):
            raise ValueError("Bump the release version before merging to main.")
    if git("tag", "--list", f"v{version}").strip():
        raise ValueError("This release tag already exists.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="")
    changelog = parser.add_mutually_exclusive_group()
    changelog.add_argument("--require-final-changelog", action="store_true")
    changelog.add_argument("--finalize-changelog", type=date.fromisoformat)
    args = parser.parse_args()
    try:
        check_release(args.base)
        if args.require_final_changelog or args.finalize_changelog is not None:
            version = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
            check_changelog(version, args.finalize_changelog)
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
