"""Validate the Turnix version in package manifests and the OpenAPI snapshot."""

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


def changelog_heading(contents: str) -> re.Match[str]:
    heading = re.search(r"^## ([^\r\n]+)\r?$", contents, re.MULTILINE)
    if heading is None:
        raise ValueError("The changelog must start with an entry for the current version.")
    return heading


def finalized_changelog(contents: str, version: str, release_on: date) -> str:
    heading = changelog_heading(contents)
    if heading[1] != f"{version} (unreleased)":
        raise ValueError(f"Expected the first changelog entry to be {version} (unreleased).")
    return (
        contents[: heading.start(1)]
        + f"{version} — {release_on.isoformat()}"
        + contents[heading.end(1) :]
    )


def changelog_date(contents: str, version: str) -> date:
    heading = re.fullmatch(
        rf"{re.escape(version)} — (\d{{4}}-\d{{2}}-\d{{2}})", changelog_heading(contents)[1]
    )
    if heading is None:
        raise ValueError(
            "The release commit must contain a dated changelog entry for the current version."
        )
    return date.fromisoformat(heading[1])


def check_release(base: str) -> None:
    version = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
    current = version_tuple(version)
    package = json.loads(Path("frontend/package.json").read_text())
    lock = json.loads(Path("frontend/package-lock.json").read_text())
    if {package["version"], lock["version"], lock["packages"][""]["version"]} != {version}:
        raise ValueError("The Python package and frontend manifests must have the same version.")
    openapi_version = json.loads(Path("openapi.json").read_text())["info"]["version"]
    if openapi_version != version:
        raise ValueError(
            f"openapi.json declares {openapi_version}, but pyproject.toml declares {version}."
        )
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
    parser.add_argument("--require-final-changelog", action="store_true")
    args = parser.parse_args()
    try:
        check_release(args.base)
        if args.require_final_changelog:
            version = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
            changelog_date(Path("CHANGELOG.md").read_text(encoding="utf-8"), version)
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
