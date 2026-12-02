"""Prepare and validate the single Turnix promotion pull request."""

import argparse
import base64
import json
import subprocess
import tomllib
from datetime import UTC, datetime
from urllib.parse import urlencode

from check_release import changelog_date, finalized_changelog, git, version_tuple

CHANGELOG = "CHANGELOG.md"
DEVELOPMENT = "refs/remotes/origin/development"
CREATE_COMMIT = """
mutation($input: CreateCommitOnBranchInput!) {
  createCommitOnBranch(input: $input) {
    commit { oid }
  }
}
"""


def version_at(ref: str) -> str:
    return tomllib.loads(git("show", f"{ref}:pyproject.toml"))["project"]["version"]


def changelog_at(ref: str) -> str:
    return subprocess.check_output(["git", "show", f"{ref}:{CHANGELOG}"]).decode("utf-8")


def validate_promotion(branch: str, head: str, development: str) -> str:
    revision, *parents = git("rev-list", "--parents", "-n", "1", head).split()
    if (
        len(parents) != 1
        or parents[0] not in git("rev-list", "--first-parent", development).split()
    ):
        raise ValueError("The promotion commit must have one parent on development.")
    source = parents[0]
    version = version_at(source)
    version_tuple(version)
    if branch != f"release/{version}":
        raise ValueError("The release branch must match the version from development.")
    changes = git("diff", "--name-only", "--no-renames", source, revision).splitlines()
    if changes != [CHANGELOG]:
        raise ValueError("A promotion commit may change only CHANGELOG.md.")
    if (
        git("ls-tree", source, CHANGELOG).split()[0]
        != git("ls-tree", revision, CHANGELOG).split()[0]
    ):
        raise ValueError("A promotion commit must preserve the changelog file mode.")
    contents = changelog_at(revision)
    expected = finalized_changelog(changelog_at(source), version, changelog_date(contents, version))
    if contents != expected:
        raise ValueError("A promotion commit may change only the date in the release heading.")
    return source


def github(resource: str, data: dict | None = None, *, method: str = "GET"):
    command = ["gh", "api", resource]
    if data is not None:
        command.extend(["--method", "POST", "--input", "-"])
    elif method != "GET":
        command.extend(["--method", method])
    result = subprocess.run(
        command,
        input=json.dumps(data) if data is not None else None,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout) if result.stdout else None


def release_ref(repo: str, branch: str) -> dict | None:
    ref = f"refs/heads/{branch}"
    refs = github(f"repos/{repo}/git/matching-refs/heads/{branch}")
    return next((entry for entry in refs if entry["ref"] == ref), None)


def prepare(repo: str) -> str:
    api = f"repos/{repo}"
    development = github(f"{api}/git/ref/heads/development")["object"]["sha"]
    main = github(f"{api}/git/ref/heads/main")["object"]["sha"]
    version = version_at(development)
    if version_tuple(version) <= version_tuple(version_at(main)):
        raise ValueError("Development must declare a newer version than main.")

    branch = f"release/{version}"
    ref = f"refs/heads/{branch}"
    branch_ref = release_ref(repo, branch)
    head = branch_ref["object"]["sha"] if branch_ref else None
    if head is None or head == development:
        contents = finalized_changelog(changelog_at(development), version, datetime.now(UTC).date())
        if branch_ref is None:
            branch_ref = github(f"{api}/git/refs", {"ref": ref, "sha": development})
        result = github(
            "graphql",
            {
                "query": CREATE_COMMIT,
                "variables": {
                    "input": {
                        "branch": {"id": branch_ref["node_id"]},
                        "expectedHeadOid": development,
                        "message": {"headline": f"Finalize Turnix {version} changelog"},
                        "fileChanges": {
                            "additions": [
                                {
                                    "path": CHANGELOG,
                                    "contents": base64.b64encode(contents.encode()).decode(),
                                }
                            ]
                        },
                    }
                },
            },
        )
        head = result["data"]["createCommitOnBranch"]["commit"]["oid"]
    elif validate_promotion(branch, head, development) != development:
        raise ValueError(f"{branch} pins an older snapshot. Review the existing promotion first.")

    commit = github(f"{api}/commits/{head}")
    if not commit["commit"]["verification"]["verified"]:
        raise ValueError("GitHub did not verify the signature of the promotion commit.")
    current_ref = release_ref(repo, branch)
    if current_ref is None or current_ref["object"]["sha"] != head:
        raise ValueError("The release branch changed during preparation.")
    query = urlencode({"head": f"{repo.split('/')[0]}:{branch}", "base": "main", "state": "open"})
    opened = github(f"{api}/pulls?{query}")
    if opened:
        return opened[0]["html_url"]
    title = f"Promote Turnix {version} to main"
    body = (
        f"Promotes development at `{development}` and dates the changelog in UTC.\n\n"
        "The code owner reviews and approves this PR on GitHub, then selects "
        "**Create a merge commit** once all checks pass."
    )
    return github(f"{api}/pulls", {"head": branch, "base": "main", "title": title, "body": body})[
        "html_url"
    ]


def cleanup(repo: str, number: int, release_app: str) -> None:
    pull = github(f"repos/{repo}/pulls/{number}")
    head = pull["head"]
    branch = head["ref"]
    if (
        not release_app
        or not pull["merged"]
        or pull["base"]["ref"] != "main"
        or (head["repo"] or {}).get("full_name") != repo
        or pull["user"]["login"].casefold() != release_app.casefold()
        or not branch.startswith("release/")
    ):
        return
    version_tuple(branch.removeprefix("release/"))
    branch_ref = release_ref(repo, branch)
    if branch_ref and branch_ref["object"]["sha"] == head["sha"]:
        github(f"repos/{repo}/git/refs/heads/{branch}", method="DELETE")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare_command = commands.add_parser("prepare")
    prepare_command.add_argument("repository")
    validate_command = commands.add_parser("validate")
    validate_command.add_argument("branch")
    validate_command.add_argument("head")
    validate_command.add_argument("--development", default=DEVELOPMENT)
    cleanup_command = commands.add_parser("cleanup")
    cleanup_command.add_argument("repository")
    cleanup_command.add_argument("number", type=int)
    cleanup_command.add_argument("release_app")
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            print(prepare(args.repository))
        elif args.command == "validate":
            print(validate_promotion(args.branch, args.head, args.development))
        else:
            cleanup(args.repository, args.number, args.release_app)
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.stderr or str(error)) from error
    except (KeyError, OSError, ValueError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
