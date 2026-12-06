import asyncio
import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from omniws.agents.acp import AcpError
from omniws.agents.agy import AgyAgent, model_options, parse_models, parse_usage
from omniws.main import create_app
from omniws.providers.registry import Registry

from .conftest import PASSWORD, FakeProvider, make_settings
from .test_agents import fake_executable, follow


def client_for(tmp_path, executable=None, **values):
    config = make_settings(tmp_path, **values)
    agent = AgyAgent(config, executable=executable or fake_executable(tmp_path))
    app = create_app(config, web_dist=Path("/nonexistent"), registry=Registry(config, {"fake": FakeProvider("fake")}),
                     agents={"agy": agent})
    return app, agent


FAKE_AGY_SCRIPT = r"""
import json
import os
import sys

LOG_PATH = os.environ.get("FAKE_AGY_LOG") or ""
USAGE_PATH = os.environ.get("FAKE_AGY_USAGE_COUNT") or ""

MODELS = {
    "gemini-4-neon": ("Gemini 4 Neon", ["low", "medium", "high", "xhigh"], "high"),
    "claude-opus-5-5": ("Claude Opus 5.5", ["low", "medium", "high"], "high"),
    "gemini-pro-orchestrator": ("Orchestrator (Carbon)", [], None),
}

def record(entry):
    if LOG_PATH:
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

def config_options(model_id, effort):
    opts = [{
        "id": "model",
        "name": "Model",
        "category": "model",
        "type": "select",
        "currentValue": model_id,
        "options": [{"value": mid, "name": info[0]} for mid, info in MODELS.items()],
    }]
    levels = MODELS[model_id][1]
    if levels:
        opts.append({
            "id": "thought_level",
            "name": "Thinking Level",
            "category": "thought_level",
            "type": "select",
            "currentValue": effort or MODELS[model_id][2],
            "options": [{"value": lv, "name": lv.capitalize()} for lv in levels],
        })
    return opts

def main():
    if sys.argv[1:2] == ["models"]:
        print("gemini-4-neon-high\tGemini 4 Neon (High)")
        print("gemini-4-neon-xhigh\tGemini 4 Neon (XHigh)")
        print("gemini-4-neon-medium\tGemini 4 Neon (Medium)")
        print("gemini-4-neon-low\tGemini 4 Neon (Low)")
        print("claude-opus-5-5-low\tClaude Opus 5.5 (Low)")
        print("claude-opus-5-5-medium\tClaude Opus 5.5 (Medium)")
        print("claude-opus-5-5-high\tClaude Opus 5.5 (High)")
        print("gemini-pro-orchestrator\tOrchestrator (Carbon)")
        return
    if sys.argv[1:3] == ["-p", "/usage"]:
        turns = 0
        if USAGE_PATH and os.path.exists(USAGE_PATH):
            turns = int(open(USAGE_PATH).read().strip() or "0")
        rem = max(0.0, 0.90 - turns * 0.05)
        print(json.dumps({
            "conversation_id": "",
            "status": "SUCCESS",
            "duration_seconds": 0,
            "num_turns": 0,
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "buckets": [
                                {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.96, "reset_time": "2026-12-12T07:33:33Z"},
                                {"id": "gemini-5h", "window": "5h", "remaining_fraction": rem, "reset_time": "2026-12-05T12:33:33Z"},
                            ],
                        },
                        {
                            "name": "Claude and GPT models",
                            "buckets": [
                                {"id": "3p-weekly", "window": "weekly", "remaining_fraction": 1.0, "reset_time": "1970-01-01T00:00:00Z"},
                                {"id": "3p-5h", "window": "5h", "remaining_fraction": 1.0, "reset_time": "1970-01-01T00:00:00Z"},
                            ],
                        },
                    ],
                },
            },
        }))
        return
    sessions = {}
    def send(msg):
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", **msg}) + "\n")
        sys.stdout.flush()
    for line in sys.stdin:
        msg = json.loads(line)
        method, params, rid = msg.get("method"), msg.get("params") or {}, msg.get("id")
        if method == "initialize":
            send({"id": rid, "result": {"protocolVersion": 1, "agentCapabilities": {"loadSession": True, "sessionCapabilities": {"resume": {}}}}})
        elif method == "session/new":
            sid = f"agy_{len(sessions) + 1}"
            sessions[sid] = ["gemini-4-neon", "high"]
            send({"id": rid, "result": {
                "sessionId": sid,
                "models": {
                    "availableModels": [
                        {"modelId": "gemini-4-neon-low", "name": "Gemini 4 Neon (Low)"},
                        {"modelId": "gemini-4-neon-medium", "name": "Gemini 4 Neon (Medium)"},
                        {"modelId": "gemini-4-neon-high", "name": "Gemini 4 Neon (High)"},
                        {"modelId": "gemini-4-neon-xhigh", "name": "Gemini 4 Neon (XHigh)"},
                        {"modelId": "claude-opus-5-5-low", "name": "Claude Opus 5.5 (Low)"},
                        {"modelId": "claude-opus-5-5-medium", "name": "Claude Opus 5.5 (Medium)"},
                        {"modelId": "claude-opus-5-5-high", "name": "Claude Opus 5.5 (High)"},
                        {"modelId": "gemini-pro-orchestrator", "name": "Orchestrator (Carbon)"},
                    ],
                    "currentModelId": "gemini-4-neon-high",
                },
                "configOptions": config_options("gemini-4-neon", "high"),
                "_meta": {"antigravity": {"tier": {"name": "Google AI Pro", "id": "g1-pro-tier"}}},
            }})
        elif method == "session/set_config_option":
            sid = params["sessionId"]
            cid, val = params["configId"], params["value"]
            record({"op": "set_config_option", "configId": cid, "value": val})
            if cid == "model":
                if val not in MODELS:
                    send({"id": rid, "error": {"code": -32602, "message": "unknown model"}})
                else:
                    sessions[sid] = [val, MODELS[val][2]]
                    send({"id": rid, "result": {"configOptions": config_options(*sessions[sid])}})
            elif cid == "thought_level":
                cur_model = sessions[sid][0]
                if val not in MODELS[cur_model][1]:
                    send({"id": rid, "error": {"code": -32602, "message": f'Thinking level "{val}" is not offered for model "{MODELS[cur_model][0]}"'}})
                else:
                    sessions[sid][1] = val
                    send({"id": rid, "result": {"configOptions": config_options(*sessions[sid])}})
        elif method == "session/prompt":
            sid = params["sessionId"]
            model_id, effort = sessions[sid]
            record({"op": "prompt", "model": model_id, "effort": effort})
            if USAGE_PATH:
                turns = int(open(USAGE_PATH).read().strip() or "0") if os.path.exists(USAGE_PATH) else 0
                open(USAGE_PATH, "w").write(str(turns + 1))
            send({"method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "usage_update", "used": 0, "size": 1048576}}})
            send({"method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"ok:{model_id}:{effort}"}}}})
            send({"method": "session/update", "params": {"sessionId": sid, "update": {"sessionUpdate": "usage_update", "used": 4321, "size": 1048576}}})
            send({"id": rid, "result": {"stopReason": "end_turn", "usage": {
                "inputTokens": 4000, "outputTokens": 120, "cachedReadTokens": 1500, "cachedWriteTokens": 0, "thoughtTokens": 201,
            }}})

main()
"""


def fake_agy_executable(tmp_path: Path, log_path: Path, usage_path: Path) -> str:
    script = tmp_path / "fake-agy.py"
    script.write_text(FAKE_AGY_SCRIPT, encoding="utf-8")
    wrapper = tmp_path / "fake-agy"
    wrapper.write_text(
        f"#!{sys.executable}\n"
        f"import os, runpy\n"
        f"os.environ['FAKE_AGY_LOG'] = {str(log_path)!r}\n"
        f"os.environ['FAKE_AGY_USAGE_COUNT'] = {str(usage_path)!r}\n"
        f"runpy.run_path({str(script)!r}, run_name='__main__')\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o700)
    return str(wrapper)


def test_agy_is_off_until_env_allows_it(tmp_path):
    app, agent = client_for(tmp_path)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        entry = next(item for item in client.get("/api/executors").json() if item["id"] == "agy")
        assert entry["configured"] is False and entry["setting"] == "OMNI_ALLOW_AGY=true" and entry["models"] == []
        conversation = client.post("/api/conversations", json={"mode": "chat"}).json()
        response = client.post(f"/api/conversations/{conversation['id']}/messages",
                               json={"text": "hi", "provider": "agy", "model": "default"})
        assert response.status_code == 400
        # The settings screen can't turn it on either
        assert client.put("/api/settings/permissions", json={"omni_allow_agy": True}).status_code == 400


def test_agy_runs_code_turns_over_acp_with_approvals(tmp_path):
    app, agent = client_for(tmp_path, omni_allow_agy=True)
    assert agent.acp_argv()[1:] == ["acp"]
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        client.post("/api/projects", json={"name": "app", "git_init": False})
        entry = next(item for item in client.get("/api/executors").json() if item["id"] == "agy")
        assert entry["configured"] and entry["models"][0]["id"] == "default" and entry["modes"] == ["chat", "code"]
        conversation = client.post("/api/conversations", json={"mode": "code", "project": "app"}).json()
        started = client.post(f"/api/conversations/{conversation['id']}/messages",
                              json={"text": "書いて", "provider": "agy", "model": "default"}).json()
        events = follow(client, started["run_id"])
        assert any(event[0] == "permission" for event in events)
        assert (tmp_path / "projects" / "app" / "hello.txt").read_text() == "hi\n"
        detail = client.get(f"/api/conversations/{conversation['id']}").json()
        assert detail["messages"][-1]["status"] == "complete" and detail["messages"][-1]["agent"] == "agy"


def test_agy_learns_models_from_a_session_and_reports_logins(tmp_path):
    config = make_settings(tmp_path, omni_allow_agy=True)
    agent = AgyAgent(config, executable="/bin/true")
    agent.remember_options({"configOptions": [{"id": "model", "options": [
        {"group": "Google", "options": [{"value": "gemini-x", "name": "Gemini X"}]},
        {"value": "claude-y", "name": "Claude Y"}]}]})
    assert model_options({"configOptions": []}) == []
    models = asyncio.run(agent.list_models())
    assert [model.id for model in models] == ["default", "gemini-x", "claude-y"]
    assert json.loads((config.omni_data_dir / "agy-models.json").read_text())[0]["name"] == "Gemini X"
    error = agent.session_error(AcpError(-32000, "Authentication required"))
    assert error.code == "auth" and "ログイン" in error.message


def test_agy_parse_models_options_and_usage():
    parsed = parse_models(
        "Fetching available models...\n"
        "gemini-4-neon-high\tGemini 4 Neon (High)\n"
        "gemini-4-neon-xhigh\tGemini 4 Neon (XHigh)\n"
        "gemini-4-neon-low\tGemini 4 Neon (Low)\n"
        "gemini-4-neon-medium\tGemini 4 Neon (Medium)\n"
        "gemini-pro-orchestrator-neon\tOrchestrator (Neon)\n"
        "claude-opus-5-5-high\tClaude Opus 5.5 (High)\n"
        "claude-opus-5-5-low\tClaude Opus 5.5 (Low)\n"
    )
    assert parsed == [
        {"id": "gemini-4-neon", "name": "Gemini 4 Neon", "efforts": ["low", "medium", "high", "xhigh"]},
        {"id": "gemini-pro-orchestrator-neon", "name": "Orchestrator (Neon)", "efforts": []},
        {"id": "claude-opus-5-5", "name": "Claude Opus 5.5", "efforts": ["low", "high"]},
    ]
    from_session = model_options({
        "configOptions": [
            {"id": "model", "currentValue": "gemini-4-neon", "options": [
                {"value": "gemini-4-neon", "name": "Gemini 4 Neon"},
                {"value": "gemini-pro-orchestrator", "name": "Orchestrator (Carbon)"},
            ]},
            {"id": "thought_level", "currentValue": "high", "options": [
                {"value": "low", "name": "Low"}, {"value": "xhigh", "name": "Extra"},
            ]},
        ],
        "models": {"availableModels": [
            {"modelId": "gemini-4-neon-medium", "name": "Gemini 4 Neon (Medium)"},
            {"modelId": "gemini-4-neon-high", "name": "Gemini 4 Neon (High)"},
            {"modelId": "gemini-pro-orchestrator", "name": "Orchestrator (Carbon)"},
        ]},
    })
    assert from_session == [
        {"id": "gemini-4-neon", "name": "Gemini 4 Neon", "efforts": ["low", "medium", "high", "xhigh"]},
        {"id": "gemini-pro-orchestrator", "name": "Orchestrator (Carbon)"},
    ]
    windows = parse_usage({
        "command": {"name": "usage", "data": {"groups": [
            {"name": "Gemini Models", "buckets": [
                {"window": "weekly", "remaining_fraction": 0.978, "reset_time": "2026-12-12T07:33:33Z"},
                {"window": "5h", "remaining_fraction": 0.922, "reset_time": "2026-12-05T12:33:33Z"},
            ]},
            {"name": "Claude and GPT models", "buckets": [
                {"window": "weekly", "remaining_fraction": 1, "reset_time": "1970-01-01T00:00:00Z"},
                {"window": "5h", "remaining_fraction": 1, "reset_time": "1970-01-01T00:00:00Z"},
            ]},
        ]}},
    }, now=1796450000)
    assert [(w["label"], w["usedPercent"], w["resetsAt"] is not None) for w in windows] == [
        ("Gemini 5時間", 8, True),
        ("Gemini 週", 2, True),
        ("Claude/GPT 5時間", 0, False),
        ("Claude/GPT 週", 0, False),
    ]


def test_agy_models_efforts_and_usage_end_to_end(tmp_path):
    log_path = tmp_path / "agy.log"
    usage_path = tmp_path / "agy-turns.txt"
    app, _agent = client_for(tmp_path, executable=fake_agy_executable(tmp_path, log_path, usage_path), omni_allow_agy=True)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        entry = next(item for item in client.get("/api/executors").json() if item["id"] == "agy")
        models = {m["id"]: m for m in entry["models"]}
        assert models["gemini-4-neon"]["efforts"] == ["low", "medium", "high", "xhigh"]
        assert models["claude-opus-5-5"]["efforts"] == ["low", "medium", "high"]
        assert models["gemini-pro-orchestrator"]["efforts"] == []
        assert entry["usage"]["windows"][0]["label"] == "Gemini 5時間"
        assert entry["usage"]["windows"][0]["usedPercent"] == 10

        accounts = client.get("/api/settings/accounts").json()
        assert accounts["agy"]["signed_in"] is True
        assert accounts["agy"]["usage"]["windows"][0]["usedPercent"] == 10

        conv = client.post("/api/conversations", json={"mode": "chat"}).json()
        # Turn 1: explicit model + xhigh effort
        r1 = client.post(f"/api/conversations/{conv['id']}/messages",
                         json={"text": "t1", "provider": "agy", "model": "gemini-4-neon", "effort": "xhigh"}).json()
        follow(client, r1["run_id"])
        detail = client.get(f"/api/conversations/{conv['id']}").json()
        reply1 = detail["messages"][-1]
        assert reply1["status"] == "complete"
        assert reply1["content"][0]["text"] == "ok:gemini-4-neon:xhigh"
        assert reply1["usage"]["inputTokens"] == 4000
        assert reply1["usage"]["outputTokens"] == 120
        assert reply1["usage"]["cacheReadTokens"] == 1500
        assert reply1["usage"]["reasoningTokens"] == 201
        assert reply1["usage"]["contextUsed"] == 4321
        assert reply1["usage"]["contextWindow"] == 1048576

        # Quota and plan updated after the turn
        entry_after = next(item for item in client.get("/api/executors").json() if item["id"] == "agy")
        assert entry_after["label"] == "Antigravity（Google AI Pro）"
        assert entry_after["usage"]["windows"][0]["usedPercent"] == 15

        # Turn 2: effort=None restores default effort ("high")
        r2 = client.post(f"/api/conversations/{conv['id']}/messages",
                         json={"text": "t2", "provider": "agy", "model": "gemini-4-neon", "effort": None}).json()
        follow(client, r2["run_id"])
        reply2 = client.get(f"/api/conversations/{conv['id']}").json()["messages"][-1]
        assert reply2["content"][0]["text"] == "ok:gemini-4-neon:high"

        # Turn 3: switch model + effort
        r3 = client.post(f"/api/conversations/{conv['id']}/messages",
                         json={"text": "t3", "provider": "agy", "model": "claude-opus-5-5", "effort": "medium"}).json()
        follow(client, r3["run_id"])
        reply3 = client.get(f"/api/conversations/{conv['id']}").json()["messages"][-1]
        assert reply3["content"][0]["text"] == "ok:claude-opus-5-5:medium"

        # Turn 4: unsupported effort reports a clear error
        r4 = client.post(f"/api/conversations/{conv['id']}/messages",
                         json={"text": "t4", "provider": "agy", "model": "gemini-pro-orchestrator", "effort": "low"}).json()
        follow(client, r4["run_id"])
        reply4 = client.get(f"/api/conversations/{conv['id']}").json()["messages"][-1]
        assert reply4["status"] == "error" and reply4["error"]["code"] == "bad_request"


def test_agy_logged_out_does_not_probe_usage(tmp_path):
    marker = tmp_path / "usage-called"
    wrapper = tmp_path / "logged-out-agy"
    wrapper.write_text(
        f"#!{sys.executable}\n"
        f"import sys, pathlib\n"
        f"if sys.argv[1:2] == ['models']:\n"
        f"    sys.stderr.write('Error: Please sign in to view available models.\\n')\n"
        f"    sys.exit(1)\n"
        f"if sys.argv[1:3] == ['-p', '/usage']:\n"
        f"    pathlib.Path({str(marker)!r}).write_text('called')\n"
        f"    sys.exit(1)\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o700)
    app, _agent = client_for(tmp_path, executable=str(wrapper), omni_allow_agy=True)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        entry = next(item for item in client.get("/api/executors").json() if item["id"] == "agy")
        assert entry["usage"] is None and [m["id"] for m in entry["models"]] == ["default"]
        accounts = client.get("/api/settings/accounts").json()
        assert accounts["agy"]["signed_in"] is False and accounts["agy"]["usage"] is None
        assert not marker.exists()
