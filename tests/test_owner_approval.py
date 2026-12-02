import runpy
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "check_owner_approval.py"
SCRIPT_NAMESPACE = runpy.run_path(str(SCRIPT))
decision = SCRIPT_NAMESPACE["decision"]
reconcile = SCRIPT_NAMESPACE["reconcile"]
publish = SCRIPT_NAMESPACE["publish"]
REPO = "strigonix/turnix"
OWNER = "jayanezj"
PUBLISHER = "turnix-publisher[bot]"
RELEASE_APP = "turnix-release"


def pull_for(author: str = "contributor", branch: str = "feature/example") -> dict[str, Any]:
    return {
        "number": 6,
        "state": "open",
        "draft": False,
        "user": {"login": author, "type": "Bot" if author == PUBLISHER else "User"},
        "base": {"ref": "development", "sha": "base"},
        "head": {"ref": branch, "sha": "head", "repo": {"full_name": REPO}},
    }


def review(number: int, state: str, user: str = OWNER, sha: str = "head") -> dict[str, Any]:
    return {
        "id": number,
        "state": state,
        "user": {"login": user},
        "commit_id": sha,
        "submitted_at": f"2026-12-02T09:00:{number:02d}Z",
    }


@pytest.mark.parametrize(
    ("reviews", "approved"),
    [
        ([], False),
        ([review(1, "APPROVED", user="other")], False),
        ([review(1, "APPROVED", sha="previous")], False),
        ([review(1, "APPROVED")], True),
        ([review(2, "COMMENTED"), review(1, "APPROVED")], True),
        ([review(1, "APPROVED"), review(2, "CHANGES_REQUESTED")], False),
        ([review(1, "APPROVED"), review(2, "DISMISSED")], False),
        ([review(2, "APPROVED"), review(1, "DISMISSED")], True),
    ],
)
def test_external_pr_requires_the_owners_current_approval(
    reviews: list[dict[str, Any]], approved: bool
) -> None:
    pull = pull_for()
    pull["head"]["repo"]["full_name"] = "contributor/turnix"
    assert decision(pull, reviews, REPO, OWNER, PUBLISHER)[0] is approved


def test_own_pr_and_authenticated_publisher_are_the_only_exceptions() -> None:
    assert decision(pull_for(OWNER), [], REPO, OWNER, PUBLISHER)[0] is True
    migration = pull_for(PUBLISHER, "migrations/boe")
    assert decision(migration, [], REPO, OWNER, PUBLISHER)[0] is True
    assert decision(migration, [], REPO, OWNER, "")[0] is False
    migration["head"]["repo"]["full_name"] = "publisher/turnix"
    assert decision(migration, [], REPO, OWNER, PUBLISHER)[0] is False
    migration = pull_for("contributor", "migrations/boe")
    assert decision(migration, [], REPO, OWNER, PUBLISHER)[0] is False
    migration = pull_for(PUBLISHER, "migrations/boe")
    migration["base"]["ref"] = "main"
    assert decision(migration, [], REPO, OWNER, PUBLISHER)[0] is False


@pytest.mark.parametrize(
    ("second_pull", "head_changes", "expected"),
    [(False, False, [True]), (False, True, []), (True, False, [False, False])],
)
def test_check_uses_a_current_unambiguous_head(
    monkeypatch: pytest.MonkeyPatch, second_pull: bool, head_changes: bool, expected: list[bool]
) -> None:
    first = pull_for()
    second = deepcopy(first)
    second["number"] = 7
    pulls = {6: first, 7: second}
    calls: dict[int, int] = {}
    checks = []

    def get(resource: str) -> dict[str, Any]:
        number = int(resource.rsplit("/", 1)[1])
        calls[number] = calls.get(number, 0) + 1
        fresh = deepcopy(pulls[number])
        if head_changes and calls[number] > 1:
            fresh["head"]["sha"] = "new-head"
        return fresh

    def pages(resource: str) -> list[dict[str, Any]]:
        if resource.endswith("base=development"):
            return [{"number": 6}, {"number": 7}] if second_pull else [{"number": 6}]
        if resource.endswith("base=main"):
            return []
        assert resource.endswith("/reviews")
        return [review(1, "APPROVED")]

    def post(api: str, app_slug: str, pull: dict[str, Any], approved: bool, summary: str) -> None:
        assert app_slug == RELEASE_APP
        assert pull["head"]["sha"] == "head"
        checks.append(approved)

    monkeypatch.setitem(reconcile.__globals__, "github", get)
    monkeypatch.setitem(reconcile.__globals__, "pages", pages)
    monkeypatch.setitem(reconcile.__globals__, "publish", post)
    reconcile(REPO, RELEASE_APP, OWNER, PUBLISHER)
    assert checks == expected


def test_withdrawn_approval_updates_only_the_review_apps_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str, dict[str, Any]]] = []
    own = {
        "id": 10,
        "app": {"slug": RELEASE_APP},
        "external_id": "turnix-owner-approval:6:head",
        "conclusion": "success",
    }
    other = {**own, "id": 11, "app": {"slug": "other-app"}}

    def fake_api(resource: str, method: str, data: dict[str, Any]) -> None:
        calls.append((resource, method, data))

    monkeypatch.setitem(publish.__globals__, "github", fake_api)
    monkeypatch.setitem(publish.__globals__, "pages", lambda *_: [other, own])
    publish(f"repos/{REPO}", RELEASE_APP, pull_for(), False, "Wait for approval.")
    assert len(calls) == 1
    resource, method, body = calls[0]
    assert (resource, method) == (f"repos/{REPO}/check-runs/10", "PATCH")
    assert body["conclusion"] == "action_required"


@pytest.mark.parametrize("used_on_another_pr", [False, True])
def test_new_check_uses_the_head_without_inheriting_other_prs_approval(
    monkeypatch: pytest.MonkeyPatch, used_on_another_pr: bool
) -> None:
    calls: list[tuple[str, str, dict[str, Any]]] = []

    def fake_api(resource: str, method: str, data: dict[str, Any]) -> None:
        calls.append((resource, method, data))

    previous = {
        "id": 11,
        "app": {"slug": RELEASE_APP},
        "external_id": "turnix-owner-approval:7:head",
    }
    monkeypatch.setitem(publish.__globals__, "github", fake_api)
    monkeypatch.setitem(
        publish.__globals__, "pages", lambda *_: [previous] if used_on_another_pr else []
    )
    publish(f"repos/{REPO}", RELEASE_APP, pull_for(), True, "Approved.")
    assert len(calls) == 1
    resource, method, body = calls[0]
    assert (resource, method) == (f"repos/{REPO}/check-runs", "POST")
    assert body["head_sha"] == "head"
    assert body["external_id"] == "turnix-owner-approval:6:head"
    assert body["conclusion"] == ("action_required" if used_on_another_pr else "success")
