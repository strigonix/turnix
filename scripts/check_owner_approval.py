"""Publish the code owner's review decision alongside CI on the pull request head."""

import argparse
import json
import os
import subprocess
from collections import Counter

CHECK = "Code owner approval"
BASES = ("development", "main")
DECISIONS = {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}


def github(resource: str, method: str = "GET", data: dict | None = None) -> dict | list:
    command = ["gh", "api", "--method", method, resource]
    if data is not None:
        command.extend(["--input", "-"])
    result = subprocess.run(
        command,
        input=json.dumps(data) if data is not None else None,
        capture_output=True,
        check=True,
        text=True,
    )
    return json.loads(result.stdout)


def pages(resource: str, key: str | None = None) -> list:
    results = []
    separator = "&" if "?" in resource else "?"
    for page in range(1, 1001):
        response = github(f"{resource}{separator}per_page=100&page={page}")
        items = response[key] if key else response
        results.extend(items)
        if len(items) < 100:
            return results
    raise ValueError(f"Too many pages for {resource}")


def decision(
    pull: dict, reviews: list[dict], repo: str, owner: str, publisher: str
) -> tuple[bool, str]:
    author = pull["user"]["login"].casefold()
    if author == owner.casefold():
        return True, "The code owner's own pull request requires no approval."
    head = pull["head"]
    if (
        publisher
        and author == publisher.casefold()
        and pull["user"]["type"] == "Bot"
        and (head["repo"] or {}).get("full_name") == repo
        and head["ref"].startswith("migrations/")
        and pull["base"]["ref"] == "development"
    ):
        return True, "The authorized migration publisher does not require human approval."
    owner_reviews = [
        review
        for review in reviews
        if (review.get("user") or {}).get("login", "").casefold() == owner.casefold()
        and review["state"] in DECISIONS
    ]
    latest = max(
        owner_reviews, key=lambda review: (review["submitted_at"], review["id"]), default=None
    )
    if latest and latest["state"] == "APPROVED" and latest["commit_id"] == head["sha"]:
        return True, "The code owner approved the current head commit."
    return False, "Wait for the code owner's approval of the current head commit."


def publish(api: str, app_slug: str, pull: dict, approved: bool, summary: str) -> None:
    sha = pull["head"]["sha"]
    external_id = f"turnix-owner-approval:{pull['number']}:{sha}"
    checks = pages(
        f"{api}/commits/{sha}/check-runs?check_name=Code%20owner%20approval&filter=all",
        "check_runs",
    )
    own_checks = [check for check in checks if (check["app"] or {}).get("slug") == app_slug]
    if any(check["external_id"] != external_id for check in own_checks):
        approved = False
        summary = "This head commit has already been associated with another pull request."
    result = {
        "name": CHECK,
        "status": "completed",
        "conclusion": "success" if approved else "action_required",
        "output": {"title": CHECK, "summary": summary},
    }
    existing = next(
        (
            check
            for check in reversed(sorted(own_checks, key=lambda item: item["id"]))
            if check["external_id"] == external_id
        ),
        None,
    )
    if existing is None:
        github(
            f"{api}/check-runs",
            "POST",
            {**result, "head_sha": sha, "external_id": external_id},
        )
    elif existing["conclusion"] != result["conclusion"] or existing["output"]["summary"] != summary:
        github(f"{api}/check-runs/{existing['id']}", "PATCH", result)


def reconcile(repo: str, app_slug: str, owner: str, publisher: str) -> None:
    api = f"repos/{repo}"
    pulls = [
        github(f"{api}/pulls/{item['number']}")
        for base in BASES
        for item in pages(f"{api}/pulls?state=open&base={base}")
    ]
    shas = Counter(pull["head"]["sha"] for pull in pulls if pull["state"] == "open")
    for pull in pulls:
        if pull["state"] != "open" or pull["base"]["ref"] not in BASES:
            continue
        head = pull["head"]["sha"]
        if shas[head] > 1:
            approved, summary = False, "More than one open PR shares this head commit."
        elif pull["draft"]:
            approved, summary = False, "The pull request is a draft."
        else:
            reviews = pages(f"{api}/pulls/{pull['number']}/reviews")
            approved, summary = decision(pull, reviews, repo, owner, publisher)
        current = github(f"{api}/pulls/{pull['number']}")
        if (
            current["state"] == "open"
            and current["draft"] == pull["draft"]
            and current["head"]["sha"] == head
            and current["base"] == pull["base"]
        ):
            publish(api, app_slug, pull, approved, summary)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository")
    args = parser.parse_args()
    owner = os.environ["TURNIX_CODE_OWNER"].strip()
    app_login = os.environ["TURNIX_RELEASE_APP_LOGIN"].strip().casefold()
    if not owner or not app_login.endswith("[bot]") or app_login == "[bot]":
        raise SystemExit("Set TURNIX_CODE_OWNER and TURNIX_RELEASE_APP_LOGIN.")
    try:
        reconcile(
            args.repository,
            app_login.removesuffix("[bot]"),
            owner,
            os.getenv("TURNIX_PUBLISHER_LOGIN", "").strip(),
        )
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.stderr or str(error)) from error


if __name__ == "__main__":
    main()
