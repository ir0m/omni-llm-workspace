"""What a workflow may do by itself, what it asks, and the record of what it did."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from omniws import project_context, workflow_output
from omniws.agents.base import PermissionRequest
from omniws.main import create_app
from omniws.providers.base import ModelInfo
from omniws.providers.registry import Registry

from .conftest import PASSWORD, FakeProvider, make_settings

PASS = '{"verdict": "pass", "summary": "問題なし", "issues": []}'


class Worker:
    """An agent that edits a file and runs two commands, each only when allowed."""

    id = label = "worker"

    def installed(self) -> bool:
        return True

    async def list_models(self):
        return [ModelInfo(id="m1", name="Model 1")]

    async def close(self) -> None:
        pass

    async def run(self, turn):
        yield {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "考え中"}}
        requests = [PermissionRequest("e", "edit", "edit", paths=["new.txt"], diff="+hi"),
                    PermissionRequest("c1", "execute", "bash", command="npm test -- --a"),
                    PermissionRequest("c2", "execute", "bash", command="npm test -- --b")]
        for asked in requests:
            yield {"sessionUpdate": "tool_call", "toolCallId": asked.tool_call_id, "kind": asked.kind, "title": asked.title,
                   "command": asked.command, "status": "pending"}
            allowed = (await turn.ask_permission(asked)).outcome != "deny"
            if allowed and asked.kind == "edit":
                (turn.cwd / "new.txt").write_text("hi\n")
            yield {"sessionUpdate": "tool_call_update", "toolCallId": asked.tool_call_id, "status": "completed" if allowed else "failed",
                   "output": "PASS" if allowed else ""}
        yield {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "できました"}}


class Editor(Worker):
    """Does its work without asking, and says how to commit it."""

    text = "changed\n"

    async def run(self, turn):
        self.prompt = turn.prompt
        (turn.cwd / "a.txt").write_text(self.text)
        (turn.cwd / "日本 語.txt").write_text("NEW\n")
        yield {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "できました\n```commit\nChange a\n\n- because\n```"}}


@pytest.fixture
def make(tmp_path):
    """An app with a project; the same data when made again (a restarted server)."""
    def build(review: str = PASS, agents=None, **values):
        settings = make_settings(tmp_path, omni_allow_terminal=True, **values)
        root = settings.omni_projects_dir / "app"
        if not root.exists():
            root.mkdir(parents=True)
            (root / "a.txt").write_text("a\n")
            for args in (["init", "-q"], ["add", "."], ["-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-qm", "init"]):
                subprocess.run(["git", "-C", str(root), *args], check=True)
        registry = Registry(settings, {"review": FakeProvider("review", chunks=[review])})
        return create_app(settings, web_dist=Path("/nonexistent"), registry=registry, agents={"worker": Worker(), "editor": Editor(), **(agents or {})})
    return build


def login(client: TestClient) -> None:
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200


def start(client: TestClient, kind: str = "verify-fix", **values) -> str:
    body = {"kind": kind, "project": "app", "goal": "直す", "coder": {"provider": "worker", "model": "m1"},
            "planner": {"provider": "review", "model": "m1"}, "evaluator": {"provider": "review", "model": "m1"}, **values}
    made = client.post("/api/workflows", json=body)
    assert made.status_code == 202, made.text
    return made.json()["id"]


def until(read, wanted, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while not wanted(value := read()):
        assert time.monotonic() < deadline, value
        time.sleep(0.02)
    return value


def status(client: TestClient, run: str, *wanted: str) -> dict:
    return until(lambda: client.get(f"/api/workflows/{run}").json(), lambda data: data["status"] in wanted)


def asked(client: TestClient) -> dict:
    return until(lambda: client.get("/api/inbox").json()["approvals"], len)[0]


def turns(client: TestClient, run: str) -> list[dict]:
    return [item for item in client.get(f"/api/workflows/{run}/output").json()["entries"] if item["type"] == "turn"]


def test_a_command_waits_for_the_user_and_can_be_remembered(make):
    with TestClient(make()) as client:
        login(client)
        run = start(client, approval_mode="auto_edit", verify_command="echo CHECKED")
        item = asked(client)
        assert (item["workflow_id"], item["kind"], item["command"], item["node_id"]) == (run, "execute", "npm test -- --a", "coder_verify")
        # The work so far can be read while it waits
        [live] = turns(client, run)
        assert live["status"] == "running" and live["blocks"][0] == {"type": "thinking", "text": "考え中"}
        url = f"/api/workflows/{run}/permissions/{item['request_id']}"
        assert client.post(f"/api/workflows/other/permissions/{item['request_id']}", json={"outcome": "allow"}).status_code == 404
        assert client.post(url, json={"outcome": "allow_always"}).status_code == 200
        done = status(client, run, "complete", "failed")
        assert done["status"] == "complete"  # the second command starts the same way
        assert done["config"]["allow_rules"] == [{"kind": "execute", "prefix": "npm test"}]
        assert client.post(url, json={"outcome": "allow"}).status_code == 404

        [turn] = turns(client, run)
        assert turn["status"] == "complete" and turn["prompt"].startswith("直す\n\n# コミット")
        assert [(entry["outcome"], entry["automatic"]) for entry in turn["decisions"]] == [("allow", True), ("allow_always", False), ("allow", True)]
        assert [block["output"] for block in turn["blocks"] if block["type"] == "tool_call"] == ["PASS"] * 3
        [check] = [entry for entry in client.get(f"/api/workflows/{run}/output").json()["entries"] if entry["type"] == "check"]
        assert check["data"]["ok"] and "CHECKED" in check["data"]["output"] and check["attempt"] == 1


def test_a_refusal_reaches_the_agent_and_the_record(make):
    with TestClient(make()) as client:
        login(client)
        run = start(client, approval_mode="ask")
        first = asked(client)
        assert first["kind"] == "edit" and first["diff"] == "+hi"
        for _ in range(3):
            item = asked(client)
            client.post(f"/api/workflows/{run}/permissions/{item['request_id']}", json={"outcome": "deny", "message": "別の方法で"})
            until(lambda: client.get("/api/inbox").json()["approvals"], lambda items: all(entry["request_id"] != item["request_id"] for entry in items))
        status(client, run, "complete")
        [turn] = turns(client, run)
        assert {block["note"] for block in turn["blocks"] if block["type"] == "tool_call"} == {"拒否: 別の方法で"}


def test_permissions_change_while_it_runs_but_never_past_the_limit(make):
    with TestClient(make()) as client:
        login(client)
        run = start(client, approval_mode="ask")
        asked(client)
        changed = client.put(f"/api/workflows/{run}/permissions", json={"approval_mode": "auto"})
        assert changed.status_code == 200 and changed.json()["config"]["approval_mode"] == "auto"
        status(client, run, "complete")
        assert client.put(f"/api/workflows/{run}/permissions", json={"approval_mode": "ask"}).status_code == 409


def test_the_env_limit_holds(make):
    with TestClient(make(omni_approval_max="auto_edit")) as client:
        login(client)
        run = start(client, approval_mode="auto")
        assert client.get(f"/api/workflows/{run}").json()["config"]["approval_mode"] == "auto_edit"
        assert asked(client)["kind"] == "execute"
        client.put(f"/api/workflows/{run}/permissions", json={"approval_mode": "auto"})
        assert asked(client)["kind"] == "execute"


def test_everything_automatic_needs_nobody(make):
    with TestClient(make()) as client:
        login(client)
        run = start(client, "plan-code-review", approval_mode="auto", auto_approve=["plan_gate", "finish_gate"])
        done = status(client, run, "complete", "failed", "waiting_approval")
        assert done["status"] == "complete", done["pending_gate"] or done["error"]
        gates = {step["node_id"]: step["summary"] for step in done["steps"] if step["node_type"] == "human_gate"}
        assert "自動で承認" in gates["plan_gate"] and "自動で承認" in gates["finish_gate"]
        assert [turn["node_id"] for turn in turns(client, run)] == ["planner", "coder", "evaluator"]


@pytest.mark.parametrize(("review", "reason"), [
    ('{"verdict": "revise", "summary": "不足", "issues": ["境界値"]}', "修正を求めています"),
    ("たぶん大丈夫です", "読み取れませんでした"),
])
def test_the_last_gate_stops_unless_the_review_passed(make, review, reason):
    with TestClient(make(review)) as client:
        login(client)
        run = start(client, "plan-code-review", approval_mode="auto", auto_approve=["plan_gate", "finish_gate"], max_review_rounds=1)
        waiting = status(client, run, "waiting_approval", "complete", "failed")
        assert waiting["pending_gate"]["node_id"] == "finish_gate" and reason in waiting["pending_gate"]["prompt"]


def test_turning_on_automatic_approval_passes_the_waiting_gate(make):
    with TestClient(make()) as client:
        login(client)
        run = start(client, "plan-code-review", approval_mode="auto")
        assert status(client, run, "waiting_approval")["pending_gate"]["node_id"] == "plan_gate"
        client.put(f"/api/workflows/{run}/permissions", json={"auto_approve": ["plan_gate"]})
        waiting = until(lambda: client.get(f"/api/workflows/{run}").json(), lambda data: (data["pending_gate"] or {}).get("node_id") == "finish_gate")
        assert waiting["status"] == "waiting_approval"


def test_planning_never_changes_anything(make):
    with TestClient(make()) as client:
        login(client)
        run = start(client, "plan-code-review", approval_mode="auto", planner={"provider": "worker", "model": "m1"})
        status(client, run, "waiting_approval")
        [turn] = turns(client, run)
        assert {entry["outcome"] for entry in turn["decisions"]} == {"deny"}
        assert not (client.app.state.settings.omni_projects_dir / "app" / "new.txt").exists()


def test_stopping_and_restarting_while_it_waits(make):
    with TestClient(make()) as client:
        login(client)
        stopped = start(client, approval_mode="ask")
        asked(client)
        assert client.post(f"/api/workflows/{stopped}/cancel").json() == {"cancelled": True}
        status(client, stopped, "cancelled")
        assert client.get("/api/inbox").json()["approvals"] == []
        assert turns(client, stopped)[0]["status"] == "cancelled"
        waiting = start(client, approval_mode="ask")
        asked(client)
    with TestClient(make()) as client:  # the server was restarted
        login(client)
        assert client.get(f"/api/workflows/{waiting}").json()["status"] == "interrupted"
        client.put(f"/api/workflows/{waiting}/permissions", json={"approval_mode": "auto"})
        assert client.post(f"/api/workflows/{waiting}/resume").status_code == 200
        status(client, waiting, "complete")
        assert [turn["status"] for turn in turns(client, waiting)] == ["cancelled", "complete"]


def test_long_output_is_shortened_and_a_cut_line_is_skipped(tmp_path):
    workflow_output.append(tmp_path, "ab-1", {"type": "turn", "blocks": [{"type": "text", "text": "x" * 100_000}]})
    with (tmp_path / "workflow-output" / "ab-1.jsonl").open("a") as stream:
        stream.write('{"type": "tu')
    [entry] = workflow_output.read(tmp_path, "ab-1")
    assert len(entry["blocks"][0]["text"]) < 31_000 and "省略" in entry["blocks"][0]["text"]
    workflow_output.append(tmp_path, "../bad", {"type": "turn"})
    assert workflow_output.read(tmp_path, "../bad") == []


def test_parallel_work_asks_at_the_same_time_and_says_which(make):
    with TestClient(make()) as client:
        login(client)
        run = start(client, "parallel-fanout", tasks=["作業A", "作業B"], use_worktree=True, approval_mode="auto_edit")
        items = until(lambda: client.get("/api/inbox").json()["approvals"], lambda found: len(found) == 2)
        assert sorted(item["task"] for item in items) == [1, 2]
        # Each names the copy it works in, and still belongs to the project of the run
        assert len({item["place"] for item in items}) == 2 and {item["project"] for item in items} == {"app"}
        assert "app" not in {item["place"] for item in items}
        # "Always" holds for the whole run, so it also answers the same question of the other task
        url = f"/api/workflows/{run}/permissions/{items[0]['request_id']}"
        assert client.post(url, json={"outcome": "allow_always"}).status_code == 200
        data = status(client, run, "waiting_approval")
        done = until(lambda: turns(client, run), lambda found: len(found) == 2 and all(turn["status"] == "complete" for turn in found))
        assert {turn["task"] for turn in done} == {1, 2} and data["status"] == "waiting_approval"


class Planner(Worker):
    """An agent that plans without writing its reply: `how` says where the plan goes instead."""

    id = label = "planner"

    def __init__(self, how: str) -> None:
        self.how = how
        self.prompts: list[str] = []

    async def run(self, turn):
        self.prompts.append(turn.prompt)
        yield {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "考え中"}}
        if self.how == "file":
            await turn.ask_permission(PermissionRequest("p", "edit", "write", paths=["/elsewhere/plan.md"], outside_project=True,
                                                        diff="--- /dev/null\n+++ b/plan.md\n@@ -0,0 +1,2 @@\n+# 計画\n+- a.txt を直す"))
        elif self.how == "change":  # a change to an existing file is no plan
            await turn.ask_permission(PermissionRequest("p", "edit", "write", paths=["README.md"], diff="@@ -1 +1 @@\n-a\n+b"))
        elif self.how == "tool":
            yield {"sessionUpdate": "plan", "entries": [{"content": "a.txt を直す", "status": "pending"}, {"content": "確かめる"}]}
        elif self.how == "second" and len(self.prompts) == 2:
            yield {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "2回目の計画"}}


@pytest.mark.parametrize(("how", "plan", "tries"), [
    ("file", "# 計画\n- a.txt を直す", 1), ("tool", "- a.txt を直す\n- 確かめる", 1), ("second", "2回目の計画", 2),
])
def test_a_plan_given_outside_the_reply_is_found(make, how, plan, tries):
    planner = Planner(how)
    with TestClient(make(agents={"planner": planner})) as client:
        login(client)
        run = start(client, "plan-code-review", planner={"provider": "planner", "model": "m1"})
        gate = status(client, run, "waiting_approval", "failed")["pending_gate"]
        assert gate["preview"] == plan and "approve" in gate["options"]
        assert len(planner.prompts) == len(turns(client, run)) == tries
        assert not list(client.app.state.settings.omni_projects_dir.rglob("plan.md"))


@pytest.mark.parametrize("how", ["nothing", "change"])
def test_an_empty_plan_is_never_carried_out(make, how):
    planner = Planner(how)
    with TestClient(make(agents={"planner": planner})) as client:
        login(client)
        run = start(client, "plan-code-review", planner={"provider": "planner", "model": "m1"}, approval_mode="auto", auto_approve=["plan_gate"])
        waiting = status(client, run, "waiting_approval", "failed")
        assert waiting["pending_gate"]["title"] == "計画が空でした" and waiting["pending_gate"]["options"] == ["revise", "reject"]
        assert client.post(f"/api/workflows/{run}/gate", json={"decision": "approve"}).status_code == 409
        planner.how = "file"  # another try with more to go on
        client.post(f"/api/workflows/{run}/gate", json={"decision": "revise", "comment": "短くてよい"})
        until(lambda: turns(client, run), lambda found: any(turn["node_id"] == "coder" for turn in found))
        assert "短くてよい" in planner.prompts[-1]


def test_allowed_commands_can_be_added_and_taken_back(make):
    with TestClient(make()) as client:
        login(client)
        run = start(client, approval_mode="auto_edit", allow_rules=[{"kind": "execute", "prefix": " npm  test "}])
        done = status(client, run, "complete", "failed")
        assert done["status"] == "complete" and done["config"]["allow_rules"] == [{"kind": "execute", "prefix": "npm test"}]

        run = start(client, approval_mode="auto_edit", allow_rules=[{"kind": "execute", "prefix": "ls"}])
        first = asked(client)
        url = f"/api/workflows/{run}/permissions"
        assert client.put(url, json={"allow_rules": []}).json()["config"]["allow_rules"] == []
        assert asked(client)["request_id"] == first["request_id"]  # taking one back answers nothing
        for bad in ({"kind": "execute", "prefix": "a; b"}, {"kind": "execute", "prefix": ""}, {"kind": "edit", "outside": True}):
            assert client.put(url, json={"allow_rules": [bad]}).status_code == 400
        client.put(url, json={"allow_rules": [{"kind": "execute", "prefix": "npm test"}]})
        status(client, run, "complete")


def test_a_run_is_deleted_with_its_record_but_not_its_files(make):
    with TestClient(make()) as client:
        login(client)
        run = start(client, approval_mode="ask")
        asked(client)
        assert client.delete(f"/api/workflows/{run}").status_code == 409  # still at work
        client.put(f"/api/workflows/{run}/permissions", json={"approval_mode": "auto"})
        status(client, run, "complete")
        settings = client.app.state.settings
        record = settings.omni_data_dir / "workflow-output" / f"{run}.jsonl"
        until(lambda: client.app.state.workflows.active(run), lambda active: not active)
        assert record.exists()
        assert client.delete(f"/api/workflows/{run}").status_code == 200
        assert not record.exists() and (settings.omni_projects_dir / "app" / "new.txt").exists()
        assert client.get(f"/api/workflows/{run}").status_code == client.delete(f"/api/workflows/{run}").status_code == 404
        waiting = start(client, "plan-code-review")
        status(client, waiting, "waiting_approval")
        until(lambda: client.app.state.workflows.active(waiting), lambda active: not active)
        assert client.delete(f"/api/workflows/{waiting}").status_code == 200
        assert client.get("/api/inbox").json()["approvals"] == []


def test_a_copy_with_changes_is_only_removed_on_purpose(make):
    with TestClient(make()) as client:
        login(client)
        run = start(client, approval_mode="ask", use_worktree=True, auto_commit=False)
        copy = asked(client)["place"]
        url = f"/api/projects/{copy}/worktree"
        assert client.delete(url, params={"discard": True}).status_code == 409  # a graph works there
        client.put(f"/api/workflows/{run}/permissions", json={"approval_mode": "auto"})
        status(client, run, "complete")
        until(lambda: client.app.state.workflows.active(run), lambda active: not active)
        folder = client.app.state.settings.omni_projects_dir / copy
        assert client.delete(url).status_code == 409 and (folder / "new.txt").exists()
        removed = client.delete(url, params={"discard": True})
        assert removed.status_code == 200, removed.text
        assert not folder.exists()


def test_planning_and_review_see_the_project_but_no_secrets(make, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("OUTSIDE")
    with TestClient(make()) as client:
        login(client)
        root = client.app.state.settings.omni_projects_dir / "app"
        for name, content in {".env": "SECRET-A", "server.pem": "SECRET-B", ".gitignore": "ignored.txt\n", "ignored.txt": "IGNORED",
                              "AGENTS.md": "NOTES", "other.txt": "UNRELATED"}.items():
            (root / name).write_text(content)
        (root / "link.txt").symlink_to(outside)
        (root / "alias.txt").symlink_to(root / ".env")
        run = start(client, "plan-code-review", goal="a.txt と link.txt と alias.txt と .env を直す", approval_mode="auto", auto_approve=["plan_gate"])
        status(client, run, "waiting_approval", "failed")
        prompts = {turn["node_id"]: turn["prompt"] for turn in turns(client, run)}
        assert "# a.txt の内容\na\n" in prompts["planner"] and "NOTES" in prompts["planner"] and "other.txt" in prompts["planner"]
        assert "server.pem" not in prompts["planner"]
        assert "+++ b/new.txt\n@@ -0,0 +1 @@\n+hi" in prompts["evaluator"]
        assert "UNRELATED" not in prompts["evaluator"].split("# Git 差分抜粋")[1].split("```\n\n")[0]  # it was there before
        for text in (prompts["planner"], prompts["evaluator"]):
            assert [word for word in ("SECRET", "OUTSIDE", "IGNORED") if word in text] == []
        assert "プロジェクトのファイル一覧" not in prompts["coder"]  # it has its own tools


def test_an_agent_that_can_read_gets_the_tools_instead_of_the_text(make):
    class Reader(Planner):
        can_read_files = True

        async def run(self, turn):
            self.reads = (turn.mode, turn.read_files)
            async for update in super().run(turn):
                yield update

    reader = Reader("tool")
    with TestClient(make(agents={"planner": reader})) as client:
        login(client)
        run = start(client, "plan-code-review", planner={"provider": "planner", "model": "m1"})
        status(client, run, "waiting_approval")
        assert reader.reads == ("chat", True) and "ファイル一覧" not in reader.prompts[0] and "読めます" in reader.prompts[0]


class Committer(Worker):
    """Changes tracked files, a secret among them, and commits what it did."""

    async def run(self, turn):
        (turn.cwd / "a.txt").write_text("COMMITTED\n")
        (turn.cwd / "日本語.txt").write_text("NEW-COMMITTED\n")
        (turn.cwd / "server.pem").write_text("SECRET-NEW\n")
        for args in (["add", "."], ["-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-qm", "work"]):
            subprocess.run(["git", "-C", str(turn.cwd), *args], check=True)
        (turn.cwd / "b.txt").write_text("LEFT\n")
        yield {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "できました"}}


def test_the_review_sees_what_was_committed_in_the_copy_but_no_secrets(make):
    with TestClient(make(agents={"committer": Committer()})) as client:
        login(client)
        run = start(client, "plan-code-review", coder={"provider": "committer", "model": "m1"}, use_worktree=True,
                    approval_mode="auto", auto_approve=["plan_gate"])
        waiting = status(client, run, "waiting_approval", "failed")
        prompt = next(turn["prompt"] for turn in turns(client, run) if turn["node_id"] == "evaluator")
        assert "+COMMITTED" in prompt and "+NEW-COMMITTED" in prompt and "LEFT" in prompt and "SECRET-NEW" not in prompt
        assert waiting["state"]["diff_summary"]["files"] == ["a.txt", "b.txt", "server.pem", "日本語.txt"]


def test_the_inbox_lists_a_graph_at_work(make):
    with TestClient(make()) as client:
        login(client)
        run = start(client, approval_mode="ask")
        asked(client)
        assert client.get("/api/inbox").json()["graphs"] == [{"workflow_id": run, "title": "直す", "project": "app"}]
        client.post(f"/api/workflows/{run}/cancel")
        status(client, run, "cancelled")
        until(lambda: client.get("/api/inbox").json()["graphs"], lambda graphs: not graphs)


def test_the_rubric_has_to_be_a_readable_file_of_the_project(make):
    with TestClient(make()) as client:
        login(client)
        root = client.app.state.settings.omni_projects_dir / "app"
        (root / "REVIEW.md").write_text("例外を握りつぶさない")
        (root / ".env").write_text("SECRET")
        body = {"kind": "plan-code-review", "project": "app", "goal": "直す", "coder": {"provider": "worker", "model": "m1"}}
        for path in (".env", "../app/.env", "/etc/hostname", "gone.md"):
            assert client.post("/api/workflows", json={**body, "rubric_path": path}).status_code == 400
        # Saved with the check, it is used when the request doesn't say
        client.put("/api/projects/app/verify-contract", json={"command": "true", "rubric_path": "REVIEW.md"})
        run = start(client, "plan-code-review", approval_mode="auto", auto_approve=["plan_gate"])
        status(client, run, "waiting_approval", "failed")
        assert "例外を握りつぶさない" in next(turn["prompt"] for turn in turns(client, run) if turn["node_id"] == "evaluator")
        client.post(f"/api/workflows/{run}/cancel")
        assert client.get(f"/api/workflows/{start(client, 'plan-code-review', rubric_path='')}").json()["config"]["rubric_path"] is None


class Tester(Worker):
    """Tries to edit and to run two commands, and claims that all is well."""

    async def run(self, turn):
        self.prompt, self.mode = turn.prompt, turn.mode
        async for update in super().run(turn):
            if update["sessionUpdate"] != "agent_message_chunk":
                yield update
        yield {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": '{"verdict": "pass", "summary": "動いた", "tried": [], "issues": []}'}}


def try_out(client: TestClient, **values) -> dict:
    """A run whose work is done without a question."""
    run = start(client, "plan-code-review", coder={"provider": "editor", "model": "m1"}, verifier={"provider": "tester", "model": "m1"},
                auto_approve=["plan_gate", "finish_gate"], **values)
    return status(client, run, "waiting_approval", "complete", "failed")


def test_trying_out_runs_commands_but_never_edits(make):
    with TestClient(make(agents={"tester": Tester()})) as client:
        login(client)
        root = client.app.state.settings.omni_projects_dir / "app"
        done = try_out(client, approval_mode="auto")
        trial = done["state"]["trial"]
        assert trial["verdict"] == "pass" and trial["commands"] == ["npm test -- --a", "npm test -- --b"], trial
        assert done["status"] == "complete" and not (root / "new.txt").exists()
        [turn] = [item for item in turns(client, done["id"]) if item["node_id"] == "verifier"]
        assert [item["outcome"] for item in turn["decisions"]] == ["deny", "allow", "allow"]


def test_trying_out_asks_like_the_rest_and_the_env_limit_holds(make):
    with TestClient(make(agents={"tester": Tester()}, omni_shell_deny="npm test -- --a")) as client:
        login(client)
        run = start(client, "plan-code-review", coder={"provider": "review", "model": "m1"}, verifier={"provider": "tester", "model": "m1"},
                    auto_approve=["plan_gate", "finish_gate"], approval_mode="auto_edit")
        item = asked(client)
        assert item["node_id"] == "verifier" and item["command"] == "npm test -- --b"
        client.post(f"/api/workflows/{run}/permissions/{item['request_id']}", json={"outcome": "deny"})
        waiting = status(client, run, "waiting_approval", "complete", "failed")
        assert waiting["state"]["trial"]["commands"] == [] and "1つも実行していません" in waiting["pending_gate"]["prompt"]


def test_the_steps_to_try_come_from_the_nearest_tracked_file(tmp_path):
    settings = make_settings(tmp_path)
    root = tmp_path / "repo"
    skill = ".claude/skills/verify/SKILL.md"
    for folder, content in {"": "ROOT", "web/": "WEB", "lib/": "UNTRACKED"}.items():
        (root / folder / skill).parent.mkdir(parents=True)
        (root / folder / skill).write_text(content)
    (root / "secret.txt").write_text("SECRET")
    (root / "api/.claude/skills/verify").mkdir(parents=True)
    (root / "api" / skill).symlink_to(root / "secret.txt")
    for args in (["init", "-q"], ["add", skill, "web", "api"]):
        subprocess.run(["git", "-C", str(root), *args], check=True)
    assert project_context.verify_steps(root, ["web/src/a.ts", "web/b.ts"], settings) == [(f"web/{skill}", "WEB")]
    assert project_context.verify_steps(root, ["api/x.py", "lib/y.py", "z.py"], settings) == [(skill, "ROOT")]
    assert project_context.verify_steps(root, ["../x.py"], settings) == [(skill, "ROOT")]
    assert project_context.verify_steps(tmp_path / "gone", ["x.py"], settings) == []


def test_research_only_reads(make):
    split = '{"angles": [{"title": "A", "question": "a.txt は何か"}]}'
    with TestClient(make(split)) as client:
        login(client)
        run = start(client, "research", coder={"provider": "worker", "model": "m1"}, approval_mode="auto", use_worktree=True, verify_command="touch x")
        done = status(client, run, "complete", "failed", "waiting_approval")
        assert done["status"] == "complete" and done["state"]["report"], done["error"]
        assert done["config"]["verify_command"] is None and done["config"]["use_worktree"] is False
        [worker] = [turn for turn in turns(client, run) if turn["node_id"] == "research"]
        assert {entry["outcome"] for entry in worker["decisions"]} == {"deny"}
        assert sorted(item.name for item in (client.app.state.settings.omni_projects_dir / "app").iterdir()) == [".git", "a.txt"]
