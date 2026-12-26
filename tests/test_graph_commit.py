"""What a graph commits by itself, and what it must leave alone."""

import subprocess

import pytest
from fastapi.testclient import TestClient

from .test_workflow_permissions import Editor, asked, login, make, start, status, until  # noqa: F401 (make is a fixture)


def git(root, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), "-c", "core.quotepath=false", "-c", "user.name=T", "-c", "user.email=t@example.com", *args],
                          check=True, capture_output=True, text=True).stdout


def root_of(client: TestClient):
    return client.app.state.settings.omni_projects_dir / "app"


def finish(client: TestClient, kind: str = "verify-fix", **values) -> dict:
    run = start(client, kind, **{"coder": {"provider": "editor", "model": "m1"}, "approval_mode": "auto", **values})
    return status(client, run, "complete", "failed", "waiting_approval")


def test_only_the_work_of_the_graph_is_committed(make):  # noqa: F811
    with TestClient(make()) as client:
        login(client)
        root = root_of(client)
        for name in ("mine.txt", "staged.txt"):
            (root / name).write_text("mine")
        (root / ".env").write_text("SECRET")
        git(root, "add", "staged.txt")
        done = finish(client)
        assert done["status"] == "complete", done["error"]
        [made] = done["state"]["commits"]
        assert made["subject"] == "Change a" and made["files"] == 2 and made["skipped"] == []
        assert git(root, "log", "-1", "--format=%B").strip() == "Change a\n\n- because"
        assert git(root, "show", "--name-only", "--format=").split("\n")[:-1] == ["a.txt", "日本 語.txt"]
        assert git(root, "status", "--porcelain", "-uall").splitlines() == ["A  staged.txt", "?? .env", "?? mine.txt"]


def test_a_file_the_user_was_working_on_is_left_and_named(make):  # noqa: F811
    with TestClient(make()) as client:
        login(client)
        root = root_of(client)
        (root / "a.txt").write_text("half done\n")
        [made] = finish(client)["state"]["commits"]
        assert made["skipped"] == ["a.txt"] and made["files"] == 1
        assert (root / "a.txt").read_text() == "changed\n" and git(root, "show", "HEAD:a.txt") == "a\n"


def test_nothing_is_committed_before_the_approval(make):  # noqa: F811
    with TestClient(make()) as client:
        login(client)
        root = root_of(client)
        for decision, count in (("reject", 1), ("approve", 2)):
            waiting = finish(client, "plan-code-review", auto_approve=["plan_gate"])
            assert waiting["pending_gate"]["node_id"] == "finish_gate" and "コミットします" in waiting["pending_gate"]["prompt"]
            assert git(root, "rev-list", "--count", "HEAD").strip() == "1"
            client.post(f"/api/workflows/{waiting['id']}/gate", json={"decision": decision})
            status(client, waiting["id"], "complete")
            assert git(root, "rev-list", "--count", "HEAD").strip() == str(count)
            git(root, "checkout", "--", ".")
            git(root, "clean", "-fdq")


def test_a_deleted_file_and_the_agents_own_commit(make):  # noqa: F811
    class Remover(Editor):
        async def run(self, turn):
            (turn.cwd / "own.txt").write_text("own")
            git(turn.cwd, "add", "own.txt")
            git(turn.cwd, "commit", "-qm", "by the agent")
            (turn.cwd / "a.txt").unlink()
            yield {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "消しました"}}

    with TestClient(make(agents={"editor": Remover()})) as client:
        login(client)
        root = root_of(client)
        [made] = finish(client)["state"]["commits"]
        assert made["already"] == 1 and made["files"] == 1 and made["subject"] == "直す"  # no message in the reply: the title
        assert git(root, "show", "--name-status", "--format=").strip() == "D\ta.txt" and git(root, "status", "--porcelain") == ""


@pytest.mark.parametrize("why", ["off", "denied", "detached", "no git"])
def test_work_that_is_not_committed_stays_and_says_why(make, why):  # noqa: F811
    with TestClient(make(**({"omni_shell_deny": "git commit"} if why == "denied" else {}))) as client:
        login(client)
        root = root_of(client)
        if why == "detached":
            git(root, "checkout", "-q", "--detach")
        if why == "no git":
            (root / ".git").rename(root.parent.parent / "gone")
        done = finish(client, auto_commit=why != "off")
        assert done["status"] == "complete" and (root / "a.txt").read_text() == "changed\n"
        if why == "off":
            assert "commits" not in done["state"]
        else:
            wanted = {"denied": "権限の上限", "detached": "ブランチを開いていない", "no git": "Git で管理されていない"}[why]
            assert wanted in done["state"]["commits"][0]["error"]
        if why != "no git":
            assert git(root, "rev-list", "--count", "HEAD").strip() == "1"


def test_two_graphs_never_work_in_one_folder(make):  # noqa: F811
    with TestClient(make()) as client:
        login(client)
        planned = start(client, "plan-code-review", approval_mode="auto")
        status(client, planned, "waiting_approval")
        until(lambda: client.app.state.workflows.active(planned), lambda active: not active)
        first = start(client, approval_mode="ask")  # a plan alone has not touched the folder
        asked(client)
        body = {"kind": "verify-fix", "project": "app", "goal": "二つ目", "coder": {"provider": "editor", "model": "m1"}}
        refused = client.post("/api/workflows", json=body)
        assert refused.status_code == 409 and "「直す」が進行中" in refused.json()["detail"]
        assert client.post(f"/api/workflows/{planned}/gate", json={"decision": "approve"}).status_code == 409
        assert client.get(f"/api/workflows/{planned}").json()["status"] == "waiting_approval"  # it can be approved later
        client.post(f"/api/workflows/{first}/cancel")
        status(client, first, "cancelled")
        until(lambda: client.app.state.workflows.active(first), lambda active: not active)
        assert client.post(f"/api/workflows/{planned}/gate", json={"decision": "approve"}).status_code == 200
