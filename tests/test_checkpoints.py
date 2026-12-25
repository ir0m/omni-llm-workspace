"""Turning a working copy back: nothing is lost, and nothing that wasn't saved is touched."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from omniws import checkpoints
from omniws.checkpoints import CheckpointError

from .conftest import make_settings
from .test_workflow_permissions import Worker, login, make, start, status, turns  # noqa: F401  (make is a fixture)


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=T", "-c", "user.email=t@example.com", *args],
                          check=True, capture_output=True, text=True).stdout


def tree(root: Path) -> dict[str, str]:
    return {path.relative_to(root).as_posix(): os.readlink(path) if path.is_symlink() else f"{path.stat().st_mode & 0o100:o}:{path.read_text()}"
            for path in sorted(root.rglob("*")) if (path.is_symlink() or path.is_file()) and ".git" not in path.relative_to(root).parts}


@pytest.fixture
def copy(tmp_path):
    source = tmp_path / "app"
    source.mkdir()
    for name, content in {"a.txt": "a\n", "gone.txt": "gone\n", ".gitignore": "build/\n*.log\n", "dir/b.txt": "b\n"}.items():
        (source / name).parent.mkdir(exist_ok=True)
        (source / name).write_text(content)
    git(source, "init", "-q", "-b", "main")
    git(source, "add", ".")
    git(source, "commit", "-qm", "init")
    root = tmp_path / "copy"
    git(source, "worktree", "add", "-q", "-b", "work", str(root))
    # Work already there before the turn, not committed
    (root / "a.txt").write_text("a\nmine\n")
    (root / "日本 語.txt").write_text("new\n")
    (root / "run.sh").write_text("#!/bin/sh\n")
    (root / "run.sh").chmod(0o755)
    (root / "link").symlink_to("a.txt")
    (root / "gone.txt").unlink()
    (root / "build").mkdir()
    (root / "build/out").write_text("artifact\n")
    (root / ".env").write_text("SECRET=1\n")
    return root


@pytest.fixture
def settings(tmp_path):
    return make_settings(tmp_path)


def test_files_and_commits_come_back_and_the_step_back_can_be_undone(copy, settings):
    index = (copy.parent / "app/.git/worktrees/copy/index").read_bytes()
    before, head, state = tree(copy), git(copy, "rev-parse", "HEAD"), git(copy, "status", "--porcelain")
    checkpoints.save(copy, "f1", "a1", "copy", settings)
    assert tree(copy) == before and git(copy, "status", "--porcelain") == state
    assert (copy.parent / "app/.git/worktrees/copy/index").read_bytes() == index

    # The turn: edits, deletions, a file where a folder was, a commit and something left uncommitted
    (copy / "a.txt").write_text("broken\n")
    (copy / "日本 語.txt").unlink()
    (copy / "dir/b.txt").unlink()
    (copy / "dir").rmdir()
    (copy / "dir").write_text("a file now\n")
    git(copy, "add", "a.txt", "dir")
    git(copy, "commit", "-qm", "agent")
    (copy / "more").mkdir()
    (copy / "more/new.txt").write_text("left\n")
    (copy / "build/out").write_text("rebuilt\n")
    after, after_head = tree(copy), git(copy, "rev-parse", "HEAD")

    checkpoints.restore(copy, "work", "f1", "a1", "b1", "copy", settings)
    assert tree(copy) == {**before, "build/out": after["build/out"]}  # what Git ignores stays as it is
    assert git(copy, "rev-parse", "HEAD") == head and git(copy, "branch", "--show-current").strip() == "work"
    assert git(copy, "status", "--porcelain").splitlines()[0] == " M a.txt" and not (copy / "more").exists()

    checkpoints.restore(copy, "work", "f1", "b1", "c1", "copy", settings)
    assert tree(copy) == after and git(copy, "rev-parse", "HEAD") == after_head
    # Neither branches nor the source folder know about it, and a secret is in no object
    assert git(copy.parent / "app", "status", "--porcelain") == "" and git(copy, "branch", "--format=%(refname:short)").split() == ["main", "work"]
    assert ".env" not in git(copy, "log", "--all", "--name-only", "--format=")
    checkpoints.forget(copy.parent / "app", "f1")
    assert "refs/omni" not in git(copy, "for-each-ref")


def test_a_file_that_was_not_saved_is_never_overwritten(copy, settings):
    (copy / "notes.txt").write_text("saved\n")
    checkpoints.save(copy, "f1", "a1", "copy", settings)
    (copy / ".gitignore").write_text("build/\nnotes.txt\n")
    (copy / "notes.txt").write_text("ignored now, so not saved\n")
    before, head = tree(copy), git(copy, "rev-parse", "HEAD")
    with pytest.raises(CheckpointError, match="重なるため"):
        checkpoints.restore(copy, "work", "f1", "a1", "b1", "copy", settings)
    assert tree(copy) == before and git(copy, "rev-parse", "HEAD") == head

    # The same with an ignored file inside a folder that has to become a file again
    (copy / ".gitignore").write_text("build/\n*.log\n")
    (copy / "notes.txt").unlink()
    (copy / "notes.txt").mkdir()
    (copy / "notes.txt/keep.log").write_text("log\n")
    before = tree(copy)
    with pytest.raises(CheckpointError, match="keep.log"):
        checkpoints.restore(copy, "work", "f1", "a1", "b1", "copy", settings)
    assert tree(copy) == before


def test_a_restore_is_refused_where_it_does_not_belong(copy, settings):
    checkpoints.save(copy, "f1", "a1", "copy", settings)
    before = tree(copy)
    for workflow, checkpoint, project in (("f1", "ffff", "copy"), ("f2", "a1", "copy"), ("f1", "a1", "other"), ("f1", "../a1", "copy")):
        with pytest.raises(CheckpointError):
            checkpoints.restore(copy, "work", workflow, checkpoint, "b1", project, settings)
    (copy.parent / "app/.git/worktrees/copy/MERGE_HEAD").write_text("x")
    with pytest.raises(CheckpointError, match="途中"):
        checkpoints.restore(copy, "work", "f1", "a1", "b1", "copy", settings)
    assert tree(copy) == before


def test_hooks_and_filters_of_the_repository_do_not_run(copy, settings):
    mark = copy.parent / "ran"
    git(copy, "config", "filter.x.clean", f"touch {mark}; cat")
    git(copy, "config", "filter.x.smudge", f"touch {mark}; cat")
    git(copy, "config", "filter.x.required", "true")
    (copy / ".gitattributes").write_text("*.txt filter=x\n")
    hook = copy.parent / "app/.git/hooks/reference-transaction"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\ntouch {mark}\n")
    hook.chmod(0o755)
    checkpoints.save(copy, "f1", "a1", "copy", settings)
    (copy / "a.txt").write_text("other\n")
    checkpoints.restore(copy, "work", "f1", "a1", "b1", "copy", settings)
    assert (copy / "a.txt").read_text() == "a\nmine\n" and not mark.exists()


def test_too_much_untracked_data_is_not_copied(copy, settings, monkeypatch):
    monkeypatch.setattr(checkpoints, "SIZE_LIMIT", 3)
    with pytest.raises(CheckpointError, match="超えています"):
        checkpoints.save(copy, "f1", "a1", "copy", settings)
    assert "refs/omni" not in git(copy, "for-each-ref")


def test_a_run_turns_its_copy_back_and_does_not_trust_old_checks(make):  # noqa: F811
    with TestClient(make(agents={"worker": Worker()})) as client:
        login(client)
        run = start(client, "plan-code-review", use_worktree=True, approval_mode="auto", auto_approve=["plan_gate"])
        waiting = status(client, run, "waiting_approval", "failed")
        copy_name = waiting["state"]["work_project"]
        folder = client.app.state.settings.omni_projects_dir / copy_name
        [turn] = [item for item in turns(client, run) if item["node_id"] == "coder"]
        assert turn["checkpoint"] is True and (folder / "new.txt").exists()
        url = f"/api/workflows/{run}/restore"

        def back(checkpoint, **values):
            return client.post(url, json={"project": copy_name, "checkpoint": checkpoint, "label": "実装と検証", **values})

        assert back(turn["id"], project="app").status_code == 404 and back("ffff").status_code == 409
        restored = back(turn["id"])
        assert restored.status_code == 200, restored.text
        entry = restored.json()["state"]["restored"][copy_name]
        assert not (folder / "new.txt").exists() and entry["stale"] and entry["label"] == "実装と検証"

        # The review was about something else: the gate stays closed until the work is as it was
        permissions = f"/api/workflows/{run}/permissions"
        client.put(permissions, json={"auto_approve": ["plan_gate", "finish_gate"]})
        still = status(client, run, "waiting_approval", "complete")
        assert still["status"] == "waiting_approval" and "前の状態に戻した" in still["pending_gate"]["prompt"]
        undone = back(entry["id"]).json()["state"]["restored"][copy_name]
        assert (folder / "new.txt").exists() and undone["undone"] and not undone["stale"]
        client.put(permissions, json={"auto_approve": ["plan_gate", "finish_gate"]})
        assert status(client, run, "waiting_approval", "complete")["status"] == "complete"

        source = client.app.state.settings.omni_projects_dir / "app"
        assert "refs/omni" in git(source, "for-each-ref")
        assert client.delete(f"/api/workflows/{run}").status_code == 200
        assert "refs/omni" not in git(source, "for-each-ref") and (folder / "new.txt").exists()


def test_the_projects_own_folder_is_not_saved_and_a_run_at_work_not_turned_back(make):  # noqa: F811
    with TestClient(make()) as client:
        login(client)
        run = start(client, approval_mode="auto")
        status(client, run, "complete")
        assert turns(client, run)[0]["checkpoint"] is False
        busy = start(client, use_worktree=True, approval_mode="ask")
        from .test_workflow_permissions import asked
        item = asked(client)
        body = {"project": item["place"], "checkpoint": "a1"}
        assert client.post(f"/api/workflows/{busy}/restore", json=body).status_code == 409
        client.post(f"/api/workflows/{busy}/cancel")
