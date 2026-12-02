"""Prepare and validate the single Turnix promotion pull request."""

import argparse
import base64
import json
import re
import subprocess
import tomllib
from datetime import UTC, date, datetime
from urllib.parse import urlencode

from check_release import changelog_date, changelog_heading, finalized_changelog, git, version_tuple

CHANGELOG = "CHANGELOG.md"
DEVELOPMENT = "refs/remotes/origin/development"
MAIN = "refs/remotes/origin/main"


def version_at(ref: str) -> str:
    return tomllib.loads(git("show", f"{ref}:pyproject.toml"))["project"]["version"]


def changelog_at(ref: str) -> str:
    return subprocess.check_output(["git", "show", f"{ref}:{CHANGELOG}"]).decode("utf-8")


def release_changelog(main: str, development: str, release_on: date) -> str:
    published = changelog_at(main)
    changelog_date(published, version_at(main))
    published_start = changelog_heading(published).start()
    draft = finalized_changelog(changelog_at(development), version_at(development), release_on)
    heading = changelog_heading(draft)
    following = re.search(r"^## ", draft[heading.end() :], re.MULTILINE)
    end = heading.end() + following.start() if following else len(draft)
    section = draft[heading.start() : end].rstrip()
    return f"{published[:published_start]}{section}\n\n{published[published_start:]}"


def merged_tree(main: str, development: str) -> str:
    result = subprocess.run(
        [
            "git",
            "merge-tree",
            "--write-tree",
            "--name-only",
            "--no-messages",
            "-z",
            main,
            development,
        ],
        capture_output=True,
    )
    if result.returncode not in {0, 1}:
        result.check_returncode()
    tree, *conflicts = result.stdout.rstrip(b"\0").decode().split("\0")
    if result.returncode == 1 and conflicts != [CHANGELOG]:
        raise ValueError(
            f"Resolve these conflicts in development before promotion: {', '.join(conflicts)}"
        )
    return tree


def promotion_tree(main: str, development: str, release_on: date) -> str:
    merged = merged_tree(main, development)
    contents = release_changelog(main, development, release_on).encode()
    blob = subprocess.check_output(
        ["git", "hash-object", "-w", "--stdin"], input=contents, text=False
    ).strip()
    entries = subprocess.check_output(["git", "ls-tree", "-z", merged]).rstrip(b"\0").split(b"\0")
    changelog = [entry for entry in entries if entry.endswith(b"\tCHANGELOG.md")]
    if len(changelog) != 1 or not changelog[0].startswith(b"100644 blob "):
        raise ValueError("The changelog must be a regular file in the promotion tree.")
    entries[entries.index(changelog[0])] = b"100644 blob " + blob + b"\tCHANGELOG.md"
    return (
        subprocess.check_output(["git", "mktree", "-z"], input=b"\0".join(entries) + b"\0")
        .decode()
        .strip()
    )


def validate_promotion(branch: str, head: str, main: str, development: str) -> str:
    revision, *parents = git("rev-list", "--parents", "-n", "1", head).split()
    if len(parents) != 2 or parents[0] != git("rev-parse", main).strip():
        raise ValueError(
            "The promotion must incorporate the current target branch as its first parent."
        )
    source = parents[1]
    if source not in git("rev-list", "--first-parent", development).split():
        raise ValueError("The second parent must be a development snapshot.")
    version = version_at(source)
    if branch != f"release/{version}" or version_tuple(version) <= version_tuple(version_at(main)):
        raise ValueError("The release branch must match a newer version from development.")
    released_on = changelog_date(changelog_at(revision), version)
    expected = promotion_tree(main, source, released_on)
    if git("rev-parse", f"{revision}^{{tree}}").strip() != expected:
        raise ValueError(
            "The promotion tree differs from the verified merge of main and development."
        )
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


def tree_entries(tree: str) -> dict[str, tuple[str, str, str]]:
    entries = {}
    for entry in git("ls-tree", "-r", "-z", tree).split("\0"):
        if entry:
            metadata, path = entry.split("\t", 1)
            mode, kind, oid = metadata.split()
            entries[path] = (mode, kind, oid)
    return entries


def publish_tree(api: str, main: str, development: str, tree: str) -> None:
    source = tree_entries(development)
    expected = tree_entries(tree)
    existing = {entry[2] for entry in (*source.values(), *tree_entries(main).values())}
    changes = []
    for name in sorted(source.keys() | expected.keys()):
        before, after = source.get(name), expected.get(name)
        if before == after:
            continue
        if after is None:
            assert before is not None
            mode, kind, _ = before
            changes.append({"path": name, "mode": mode, "type": kind, "sha": None})
            continue
        mode, kind, oid = after
        if oid not in existing:
            if kind != "blob":
                raise ValueError(f"Unknown non-blob object for {name}.")
            content = subprocess.check_output(["git", "cat-file", "blob", oid])
            blob = github(
                f"{api}/git/blobs",
                {"content": base64.b64encode(content).decode(), "encoding": "base64"},
            )
            if blob["sha"] != oid:
                raise ValueError(f"GitHub stored different contents for {name}.")
            existing.add(oid)
        changes.append({"path": name, "mode": mode, "type": kind, "sha": oid})
    result = github(
        f"{api}/git/trees",
        {"base_tree": git("rev-parse", f"{development}^{{tree}}").strip(), "tree": changes},
    )
    if result["sha"] != tree:
        raise ValueError("GitHub's tree differs from the verified local promotion tree.")


def create_promotion(api: str, main: str, development: str, version: str) -> str:
    tree = promotion_tree(main, development, datetime.now(UTC).date())
    publish_tree(api, main, development, tree)
    commit = github(
        f"{api}/git/commits",
        {"message": f"Promote Turnix {version}", "tree": tree, "parents": [main, development]},
    )
    if (
        not commit["verification"]["verified"]
        or commit["tree"]["sha"] != tree
        or [parent["sha"] for parent in commit["parents"]] != [main, development]
    ):
        raise ValueError("GitHub did not return the expected signed promotion commit.")
    return commit["sha"]


def assert_current(api: str, main: str, development: str) -> None:
    current_main = github(f"{api}/git/ref/heads/main")["object"]["sha"]
    current_development = github(f"{api}/git/ref/heads/development")["object"]["sha"]
    if (current_main, current_development) != (main, development):
        raise ValueError("Main or development changed during preparation. Run the promotion again.")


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
    if branch_ref is None:
        head = create_promotion(api, main, development, version)
        assert_current(api, main, development)
        github(f"{api}/git/refs", {"ref": ref, "sha": head})
    else:
        head = branch_ref["object"]["sha"]
        if validate_promotion(branch, head, main, development) != development:
            raise ValueError(
                f"{branch} pins an older snapshot. Review the existing promotion first."
            )
        if not github(f"{api}/git/commits/{head}")["verification"]["verified"]:
            raise ValueError("GitHub did not verify the signature of the promotion commit.")
    current_ref = release_ref(repo, branch)
    if current_ref is None or current_ref["object"]["sha"] != head:
        raise ValueError("The release branch changed during preparation.")
    query = urlencode({"head": f"{repo.split('/')[0]}:{branch}", "base": "main", "state": "open"})
    opened = github(f"{api}/pulls?{query}")
    if opened:
        return opened[0]["html_url"]
    assert_current(api, main, development)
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
    validate_command.add_argument("--main", default=MAIN)
    validate_command.add_argument("--development", default=DEVELOPMENT)
    preview_command = commands.add_parser("preview")
    preview_command.add_argument("development")
    preview_command.add_argument("--main", default=MAIN)
    cleanup_command = commands.add_parser("cleanup")
    cleanup_command.add_argument("repository")
    cleanup_command.add_argument("number", type=int)
    cleanup_command.add_argument("release_app")
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            print(prepare(args.repository))
        elif args.command == "validate":
            print(validate_promotion(args.branch, args.head, args.main, args.development))
        elif args.command == "preview":
            if version_tuple(version_at(args.development)) > version_tuple(version_at(args.main)):
                print(promotion_tree(args.main, args.development, datetime.now(UTC).date()))
        else:
            cleanup(args.repository, args.number, args.release_app)
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.stderr or str(error)) from error
    except (KeyError, OSError, ValueError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
