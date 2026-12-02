import base64
import importlib
import os
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    promotion = importlib.import_module("promote_release")

DAY = date(2026, 12, 2)
PREAMBLE = "# Changelog\n\n"
UNRELEASED_071 = PREAMBLE + "## 0.7.1 (unreleased)\n\n- Prior feature.\n"
PUBLISHED_071 = UNRELEASED_071.replace("(unreleased)", "— 2026-12-01")
UNRELEASED_072 = (
    PREAMBLE + "## 0.7.2 (unreleased)\n\n- New feature.\n\n" + PUBLISHED_071.removeprefix(PREAMBLE)
)
REPO = "strigonix/turnix"


def run_git(*args: str, data: bytes | None = None) -> str:
    return subprocess.check_output(["git", *args], input=data).decode().strip()


def fixture_commit(files: dict[str, str], *parents: str) -> str:
    run_git("read-tree", parents[0] if parents else "--empty")
    for name, contents in files.items():
        blob = run_git("hash-object", "-w", "--stdin", data=contents.encode())
        run_git("update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")
    return commit_from_tree(run_git("write-tree"), *parents)


def commit_from_tree(tree: str, *parents: str) -> str:
    payload = "\n".join(
        [
            f"tree {tree}",
            *(f"parent {parent}" for parent in parents),
            "author Test Fixture <fixture@example.org> 1000000000 +0000",
            "committer Test Fixture <fixture@example.org> 1000000000 +0000",
            "",
            "Synthetic promotion test object",
            "",
        ]
    )
    return run_git("hash-object", "-t", "commit", "-w", "--stdin", data=payload.encode())


@pytest.fixture
def history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str, str]:
    monkeypatch.chdir(tmp_path)
    if "GIT_INDEX_FILE" in os.environ:
        monkeypatch.delenv("GIT_INDEX_FILE")
    run_git("init", "--quiet")
    common = fixture_commit(
        {"pyproject.toml": '[project]\nversion = "0.7.1"\n', "CHANGELOG.md": UNRELEASED_071}
    )
    main = fixture_commit({"CHANGELOG.md": PUBLISHED_071, "hotfix.txt": "Published fix\n"}, common)
    development = fixture_commit(
        {
            "pyproject.toml": '[project]\nversion = "0.7.2"\n',
            "CHANGELOG.md": UNRELEASED_072,
            "feature.txt": "New feature\n",
        },
        common,
    )
    return common, main, development


def test_promotion_preserves_both_branch_histories_for_consecutive_releases(
    history: tuple[str, str, str],
) -> None:
    _, main, development = history
    raw_merge = subprocess.run(
        ["git", "merge-tree", "--write-tree", main, development], capture_output=True, check=False
    )
    assert raw_merge.returncode == 1
    assert b"CONFLICT (content): Merge conflict in CHANGELOG.md" in raw_merge.stdout

    tree = promotion.promotion_tree(main, development, DAY)
    release = commit_from_tree(tree, main, development)
    assert promotion.validate_promotion("release/0.7.2", release, main, development) == development
    assert run_git("show", f"{release}:feature.txt") == "New feature"
    assert run_git("show", f"{release}:hotfix.txt") == "Published fix"
    assert promotion.changelog_at(release).endswith(PUBLISHED_071.removeprefix(PREAMBLE))
    assert run_git("merge-tree", "--write-tree", main, release) == tree

    # Keep the draft of the prior release on development to model the normal branch flow.
    next_dev = fixture_commit(
        {
            "pyproject.toml": '[project]\nversion = "0.7.3"\n',
            "CHANGELOG.md": PREAMBLE
            + "## 0.7.3 (unreleased)\n\n- Next.\n\n"
            + UNRELEASED_072.removeprefix(PREAMBLE),
        },
        development,
    )
    next_tree = promotion.promotion_tree(release, next_dev, DAY)
    next_release = commit_from_tree(next_tree, release, next_dev)
    assert (
        promotion.validate_promotion("release/0.7.3", next_release, release, next_dev) == next_dev
    )
    assert "unreleased" not in promotion.changelog_at(next_release)
    assert run_git("show", f"{next_release}:hotfix.txt") == "Published fix"


def test_preflight_refuses_non_changelog_conflicts(history: tuple[str, str, str]) -> None:
    common, main, development = history
    fork_point = fixture_commit({"settings.txt": "Shared value\n"}, common)
    main = fixture_commit(
        {"settings.txt": "Main value\n", "CHANGELOG.md": promotion.changelog_at(main)},
        fork_point,
    )
    development = fixture_commit(
        {
            "settings.txt": "Development value\n",
            "CHANGELOG.md": promotion.changelog_at(development),
            "pyproject.toml": '[project]\nversion = "0.7.2"\n',
        },
        fork_point,
    )
    with pytest.raises(ValueError, match="Resolve these conflicts in development.*settings.txt"):
        promotion.promotion_tree(main, development, DAY)


def test_validation_rejects_mismatched_target_and_trees(history: tuple[str, str, str]) -> None:
    _, main, development = history
    expected = promotion.promotion_tree(main, development, DAY)
    release = commit_from_tree(expected, main, development)
    new_main = fixture_commit({"hotfix.txt": "Another fix\n"}, main)
    with pytest.raises(ValueError, match="current target branch"):
        promotion.validate_promotion("release/0.7.2", release, new_main, development)
    modified = fixture_commit({"feature.txt": "Unreviewed change\n"}, release)
    forged = commit_from_tree(run_git("rev-parse", f"{modified}^{{tree}}"), main, development)
    with pytest.raises(ValueError, match="promotion tree differs"):
        promotion.validate_promotion("release/0.7.2", forged, main, development)


@pytest.mark.parametrize("signed", [True, False])
def test_prepare_opens_only_a_verified_promotion(
    history: tuple[str, str, str], monkeypatch: pytest.MonkeyPatch, signed: bool
) -> None:
    _, main, development = history
    branch: dict[str, Any] | None = None
    head = ""
    calls: list[str] = []
    url = f"https://github.com/{REPO}/pull/7"

    def api(resource: str, data: dict[str, Any] | None = None) -> Any:
        nonlocal branch, head
        if resource.endswith("/git/ref/heads/main"):
            return {"object": {"sha": main}}
        if resource.endswith("/git/ref/heads/development"):
            return {"object": {"sha": development}}
        if "/matching-refs/" in resource:
            return [branch] if branch else []
        if resource.endswith("/git/blobs") and data:
            return {
                "sha": run_git(
                    "hash-object", "-w", "--stdin", data=base64.b64decode(data["content"])
                )
            }
        if resource.endswith("/git/trees") and data:
            paths = [entry["path"] for entry in data["tree"]]
            assert paths == ["CHANGELOG.md", "hotfix.txt"]
            return {"sha": promotion.promotion_tree(main, development, datetime.now(UTC).date())}
        if resource.endswith("/git/commits") and data:
            assert data["parents"] == [main, development]
            assert {"author", "committer", "signature"}.isdisjoint(data)
            head = commit_from_tree(data["tree"], main, development)
            return {
                "sha": head,
                "tree": {"sha": data["tree"]},
                "parents": [{"sha": main}, {"sha": development}],
                "verification": {"verified": signed},
            }
        if resource.endswith(f"/git/commits/{head}"):
            return {"verification": {"verified": signed}}
        if resource.endswith("/git/refs") and data:
            assert signed and data["sha"] == head
            branch = {"ref": data["ref"], "object": {"sha": head}}
            calls.append("branch")
            return branch
        if "/pulls?" in resource:
            return [{"html_url": url}] if "pr" in calls else []
        if resource.endswith("/pulls") and data:
            assert data["head"] == "release/0.7.2" and data["base"] == "main"
            calls.append("pr")
            return {"html_url": url}
        raise AssertionError(resource)

    monkeypatch.setattr(promotion, "github", api)
    if not signed:
        with pytest.raises(ValueError, match="expected signed promotion"):
            promotion.prepare(REPO)
        assert calls == []
        return
    assert promotion.prepare(REPO) == url
    assert promotion.prepare(REPO) == url
    assert calls == ["branch", "pr"]
