"""The automatic routing: the rules themselves, then what they do to a conversation, a graph and the settings."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient

from omniws.engine.router import (Candidate, Need, NoRoute, RoutingConfig, can_check, choose, difficulty, quota, same_model, tier_of,
                                  wanted_tier)
from omniws.events import message_chunk, usage_update
from omniws.main import create_app
from omniws.pricing import Price, cost, lookup
from omniws.providers.base import ModelInfo, ProviderError
from omniws.providers.openai_compat import OpenAICompatProvider
from omniws.providers.registry import Registry

from .conftest import PASSWORD, FakeProvider, make_settings, read_events
from .test_mcp import stdio_server
from .test_runs import new_conversation

HARD = "このシステムのアーキテクチャを設計し、並行処理の原因を分析して、トレードオフを比較してください"
BOTH = frozenset({"chat", "code"})


def api(model: str, provider: str = "anthropic", **more) -> Candidate:
    return Candidate(provider, model, **{"modes": BOTH, "price": lookup(provider, model), "attachments": frozenset({"text", "image", "pdf"}), **more})


HAIKU, SONNET, OPUS = api("claude-haiku-5-5"), api("claude-sonnet-5-6"), api("claude-opus-5-6")
APIS = [OPUS, SONNET, HAIKU]


def plan(used: float = 10, *, model: str = "gpt-6.2-sol", **window) -> Candidate:
    return Candidate("codex", model, kind="subscription", modes=BOTH, attachments=frozenset({"text", "image"}), vision=True,
                     usage={"windows": [{"label": "週", "usedPercent": used, "resetsAt": time.time() + 3600, **window}]})


def picked(candidates, need=Need(text="こんにちは"), config=RoutingConfig(), profile=None) -> str:
    return choose(candidates, need, config, profile).target.model


# --- The rules --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("profile,easy,hard", [
    ("balanced", "claude-haiku-5-5", "claude-opus-5-6"),
    ("cost_min", "claude-haiku-5-5", "claude-sonnet-5-6"),
    ("quality", "claude-sonnet-5-6", "claude-opus-5-6")])
def test_a_profile_decides_how_strong_a_model_is(profile, easy, hard):
    assert picked(APIS, profile=profile) == easy
    assert picked(APIS, Need(text=HARD), profile=profile) == hard


def test_size_names_and_prices_tell_the_tier():
    assert [difficulty(text) for text in ("ありがとう", "この関数を直して", HARD)] == ["light", "standard", "heavy"]
    assert [tier_of(name) for name in ("gemini-3.8-flash", "gpt-5.4-mini", "Claude Opus 5.6", "qwen3:8b", "llama3.3:70b", "sonnet")] == [
        "light", "light", "heavy", "light", "standard", "standard"]
    assert tier_of("something-new", Price(20, 90)) == "heavy" and tier_of("something-new", Price(0.1, 0.4)) == "light"


def test_a_subscription_comes_first_until_its_quota_runs_low():
    models = [*APIS, plan()]
    need = Need(text="この関数を直して")
    assert picked(models, need, profile="sub_first") == "gpt-6.2-sol"
    assert picked(models, need) == "gpt-6.2-sol"  # the same tier, and already paid for
    for tight in (plan(90), plan(20, status="allowed_warning"), plan(100), plan(5, status="rejected")):
        route = choose([*APIS, tight], need, RoutingConfig(), "sub_first")
        assert route.target.model == "claude-sonnet-5-6" and "サブスクの残量が少ない" in route.reason
    assert picked([plan(90)], need) == "gpt-6.2-sol"  # better than nothing
    with pytest.raises(NoRoute):
        choose([plan(100)], need, RoutingConfig())
    assert quota(plan(100, resetsAt=time.time() - 5)) == "ok"  # that window has started anew


def test_local_first():
    local = Candidate("ollama", "qwen3:8b", kind="local", modes=BOTH)
    assert picked([*APIS, plan(), local], Need(text=HARD), RoutingConfig(prefer_local=True)) == "qwen3:8b"
    assert picked([*APIS, local]) == "claude-haiku-5-5"
    assert picked([*APIS, local], profile="cost_min") == "qwen3:8b"  # costs nothing


def test_what_a_model_cannot_take_rules_it_out():
    blind = api("gpt-6-luna", "openai", vision=False)
    local = Candidate("ollama", "qwen3:8b", kind="local", modes=BOTH, attachments=frozenset({"text", "image"}))
    images = Need(text="これは？", attachments=frozenset({"image"}))
    assert picked([blind, local, SONNET], images) == "claude-sonnet-5-6"
    assert picked([plan(), SONNET], Need(text="要約して", attachments=frozenset({"pdf"}))) == "claude-sonnet-5-6"
    assert picked([plan(), OPUS], Need(text="要約して", mode="code", attachments=frozenset({"pdf", "file"}))) == "gpt-6.2-sol"  # opened by the agent
    with pytest.raises(NoRoute, match="添付"):
        choose([local], images, RoutingConfig())
    assert picked([api("claude-haiku-5-5", context_window=1000), SONNET], Need(text="あ" * 4000)) == "claude-sonnet-5-6"
    chat_only = api("claude-haiku-5-5", modes=frozenset({"chat"}))
    assert picked([chat_only, SONNET], Need(mode="code", text="hi")) == "claude-sonnet-5-6"


def test_mcp_tools_need_a_model_that_can_call_them():
    able = api("claude-opus-5-6", tools=True)
    need = Need(text="こんにちは", mcp_tools=True)
    assert picked([HAIKU, plan(), able], need) == "claude-opus-5-6"
    with pytest.raises(NoRoute, match="MCP"):
        choose([HAIKU], need, RoutingConfig())


def test_sizing_up_a_text_takes_time_in_proportion_to_its_length():
    for text in ("あ", "a", "\n", " ", " \n", "a.", "0"):
        started = time.perf_counter()
        difficulty(text * (200_000 // len(text)))
        assert time.perf_counter() - started < 1, repr(text)  # it was minutes: every start was scanned to the end again
    assert difficulty("main.py を見て") == difficulty("\n\n  def f():") == "standard" and difficulty(".py") == "light"


def test_a_model_the_service_picks_is_never_part_of_a_check():
    auto = api("openrouter/auto", "openrouter", automatic=False, price=None, open=True)
    pinned = RoutingConfig(tiers={"standard": auto.key})
    wrote = ({"provider": "openrouter", "model": "anthropic/claude-haiku-5.5"},)
    assert choose([*APIS, auto], Need(text="この関数を直して"), pinned).target is auto
    review = choose([*APIS, auto], Need(role="evaluator", exclude_models=wrote), pinned)
    assert review.target is SONNET and auto not in review.fallbacks
    assert auto not in (route := choose([*APIS, auto], Need(role="coder", mode="code", checked=True), pinned)).fallbacks and route.target is not auto
    assert not can_check([SONNET, auto], pinned, "chat") and not can_check([auto], pinned, "chat") and can_check([*APIS, auto], pinned, "chat")


def test_a_conversation_keeps_its_model_unless_it_gets_much_harder():
    previous = SONNET.key
    assert picked(APIS, Need(text="ありがとう", previous=previous)) == "claude-sonnet-5-6"
    assert picked(APIS, Need(text="ありがとう", previous=OPUS.key, history_chars=50_000)) == "claude-opus-5-6"
    assert picked(APIS, Need(text=HARD, previous=previous, history_chars=50_000)) == "claude-sonnet-5-6"  # one step: the cache is worth more
    assert picked(APIS, Need(text=HARD, previous=previous, history_chars=500)) == "claude-opus-5-6"
    assert picked(APIS, Need(text=HARD, previous=HAIKU.key, history_chars=50_000)) == "claude-opus-5-6"
    assert picked(APIS, Need(text=HARD, mode="code", previous=HAIKU.key, keep_previous=True)) == "claude-haiku-5-5"
    assert picked([*APIS, plan(95)], Need(text="この関数を直して", previous=("codex", "gpt-6.2-sol"), keep_previous=True)) == "claude-sonnet-5-6"
    assert picked(APIS, Need(text="ありがとう", avoid=(HAIKU.key,))) != "claude-haiku-5-5"


def test_the_users_model_for_a_tier_wins_and_others_are_not_chosen_by_themselves():
    free = api("some/model:free", "openrouter", automatic=False, price=Price(0, 0))
    assert picked([*APIS, free]) == "claude-haiku-5-5"
    route = choose([*APIS, free], Need(text="こんにちは"), RoutingConfig(tiers={"light": free.key}))
    assert route.target is free and "設定で指定" in route.reason
    light = RoutingConfig(tiers={"light": SONNET.key})  # what is named for light work does not stay for harder work
    assert picked([OPUS, SONNET, plan()], Need(text="この関数を直して", previous=SONNET.key), light) == "gpt-6.2-sol"
    unknown = api("brand-new-sonnet", price=None)
    assert picked([unknown, SONNET], Need(text="この関数を直して")) == "claude-sonnet-5-6"  # nobody knows what it costs


def test_steps_of_a_graph_get_what_they_need():
    tiers = {role: wanted_tier(Need(role=role, text="直す", mode="code"), "balanced") for role in ("split", "research", "coder", "verifier", "evaluator", "planner", "synthesis")}
    assert tiers == {"split": "light", "research": "light", "coder": "standard", "verifier": "standard", "evaluator": "standard",
                     "planner": "heavy", "synthesis": "heavy"}
    assert wanted_tier(Need(role="coder", text=HARD, mode="code"), "balanced") == "standard"  # starts cheap even so
    assert [wanted_tier(Need(role="coder", mode="code", attempt=n), "cost_min") for n in (1, 2, 3)] == ["light", "standard", "heavy"]
    assert wanted_tier(Need(role="coder", mode="code", escalate=True), "cost_min") == "heavy"
    assert wanted_tier(Need(role="compact", text=HARD), "quality") == "light"


def test_nobody_checks_their_own_work():
    assert same_model("anthropic/claude-sonnet-5.6", "claude-sonnet-5-6") and same_model("sonnet", "claude-sonnet-5-6")
    assert same_model("gpt-6.2-sol-2026-11-01", "openai/gpt-6.2-sol") and not same_model("gpt-5.4", "gpt-5.4-pro")
    wrote = ({"provider": "anthropic", "model": "claude-opus-5-6"}, {"provider": "anthropic", "model": "claude-sonnet-5-6"})
    also_sonnet = Candidate("claude_code", "sonnet", kind="subscription", modes=BOTH)
    models = [*APIS, also_sonnet, api("gpt-6.2-sol", "openai")]
    assert picked(models, Need(role="evaluator", exclude_models=wrote)) == "gpt-6.2-sol"
    assert picked(APIS, Need(role="evaluator", exclude_models=wrote)) == "claude-haiku-5-5"  # better none of the authors
    with pytest.raises(NoRoute, match="別のモデル"):
        choose([SONNET, also_sonnet], Need(role="evaluator", exclude_models=wrote), RoutingConfig())
    assert can_check(APIS, RoutingConfig(), "chat") and not can_check([SONNET, also_sonnet], RoutingConfig(), "chat")
    assert not can_check([SONNET], RoutingConfig(), "chat", "sonnet")


def test_costs_follow_the_price_list():
    from datetime import date
    assert cost(lookup("anthropic", "claude-opus-5-6"), uncached=1_000_000, output=100_000, cache_read=1_000_000) is not None
    assert cost(Price(4, 20, 0.2, 5), uncached=1000, output=100, cache_read=10_000, cache_write=2000) == pytest.approx(0.018)
    assert cost(lookup("openai", "gpt-6.2-sol"), uncached=300_000, output=1000) == pytest.approx(1.215)  # a long prompt
    assert lookup("openai", "gpt-6.2-sol-2026-11-01") == lookup("openai", "gpt-6.2-sol")
    assert lookup("openai", "gpt-99") is None and cost(None, uncached=5) is None
    assert [lookup("gemini", "gemini-3.8-flash", day).input for day in (date(2026, 12, 31), date(2027, 1, 1))] == [0.75, 1.5]


# --- In the app -------------------------------------------------------------------------------------------

class Service(FakeProvider):
    """A service with several models; those in `down` don't answer. Tells what each reply cost."""

    attachment_kinds = frozenset({"text", "image"})

    def __init__(self, id: str, models: tuple[str, ...], cost: float | None = None, replies: dict[str, str] | None = None) -> None:
        super().__init__(id)
        self.models, self.cost, self.replies = models, cost, replies or {}
        self.down: dict[str, ProviderError] = {}
        self.after_text = False  # fail only once a part of the reply is out

    async def list_models(self):
        return [ModelInfo(id=model, name=model) for model in self.models]

    async def stream(self, request, model=None):
        self.requests.append(request)
        failure = self.down.get(request.model)
        if failure and not self.after_text:
            raise failure
        prompt = str(request.messages[-1]["content"])
        yield message_chunk(next((text for key, text in self.replies.items() if key in prompt), f"{request.model}です"))
        if failure:
            raise failure
        yield usage_update(input_tokens=10, output_tokens=5, cost_usd=self.cost)


class Coder:
    """Stands in for OpenCode: runs any model of a service, and remembers which."""

    id = label = "opencode"

    def __init__(self, id: str = "opencode") -> None:
        self.id = self.label = id
        self.models: list[str] = []
        self.turns: list = []
        self.down: dict[str, ProviderError] = {}

    async def list_models(self):
        return [ModelInfo(id="gpt-6.2-sol", name="gpt-6.2-sol")]

    def installed(self) -> bool:
        return True

    @staticmethod
    def model_ref(provider: str, model: str) -> str:
        return f"{provider}/{model}"

    async def close(self) -> None:
        pass

    async def run(self, turn):
        self.models.append(turn.model)
        self.turns.append(turn)
        turn.on_session(turn.native_session or f"{self.id}-session")
        if failure := self.down.get(turn.model):
            yield {"sessionUpdate": "usage_update", "costUsd": 0.01}
            raise failure
        (turn.cwd / "work.txt").write_text(f"{len(self.models)}\n")
        yield message_chunk("できました")
        yield {"sessionUpdate": "usage_update", "costUsd": 0.02}


CLAUDE = ("claude-haiku-5-5", "claude-sonnet-5-6", "claude-opus-5-6")
GPT = ("gpt-6-luna", "gpt-6.2-sol", "gpt-6.3-astra")


@pytest.fixture
def services():
    return {"anthropic": Service("anthropic", CLAUDE, 0.01), "openai": Service("openai", GPT, 0.01)}


@pytest.fixture
def coder():
    return Coder()


@pytest.fixture
def make(tmp_path, services, coder):
    def build(**values):
        settings = make_settings(tmp_path, **values)
        root = settings.omni_projects_dir / "app"
        if not root.exists():
            root.mkdir(parents=True)
            (root / "a.txt").write_text("a\n")
            for args in (["init", "-q"], ["add", "."], ["-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-qm", "init"]):
                subprocess.run(["git", "-C", str(root), *args], check=True)
        app = create_app(settings, web_dist=Path("/nonexistent"), registry=Registry(settings, services), agents={"opencode": coder})
        client = TestClient(app)
        client.__enter__()
        opened.append(client)
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        return client
    opened: list[TestClient] = []
    yield build
    for client in opened:
        client.__exit__(None, None, None)


def ask(client, conversation_id: str, text: str = "こんにちは", profile: str = "balanced", **more) -> dict:
    """Sends to the routing and returns the finished reply."""
    response = client.post(f"/api/conversations/{conversation_id}/messages", json={"text": text, "provider": "router", "model": profile, **more})
    assert response.status_code == 202, response.text
    read_events(client, response.json()["run_id"])
    return client.get(f"/api/conversations/{conversation_id}").json()["messages"][-1]


def test_a_chat_records_the_model_that_answered_and_keeps_the_users_choice(make):
    client = make()
    entry = client.get("/api/executors").json()[-1]
    assert (entry["id"], entry["kind"], entry["configured"], entry["modes"]) == ("router", "router", True, ["chat", "code"])
    assert [model["id"] for model in entry["models"]] == ["balanced", "cost_min", "quality", "sub_first"]
    chat = new_conversation(client)
    reply = ask(client, chat)
    assert (reply["provider"], reply["model"]) == ("anthropic", "claude-haiku-5-5")
    assert reply["usage"]["resolvedModel"] == "claude-haiku-5-5" and "軽量向け" in reply["usage"]["routeReason"] and reply["usage"]["costUsd"] == 0.01
    assert client.get(f"/api/conversations/{chat}").json()["target"] == {"provider": "router", "model": "balanced", "effort": None}
    assert ask(client, chat, HARD)["model"] in ("claude-opus-5-6", "gpt-6.3-astra")  # much harder
    assert ask(client, chat, "ありがとう")["model"] == client.get(f"/api/conversations/{chat}").json()["messages"][3]["model"]
    log = client.get("/api/shared-log").json()
    assert '"router"' not in str(log).replace("'", '"') and "claude-haiku-5-5" in str(log)
    assert ask(client, chat, "ありがとう", profile="cost_min")["model"] == "claude-haiku-5-5"  # another choice starts anew


def test_another_model_takes_over_when_one_is_not_available(make, services):
    client = make()
    chat = new_conversation(client)
    services["anthropic"].down["claude-haiku-5-5"] = ProviderError("rate_limit", "混雑")
    reply = ask(client, chat)
    assert reply["status"] == "complete" and reply["model"] == "gpt-6-luna" and reply["provider"] == "openai"
    assert "切り替え" in reply["usage"]["routeReason"]
    assert reply["content"] == [{"type": "text", "text": "gpt-6-luna" + "です"}]
    assert services["openai"].requests[-1].messages == [{"role": "user", "content": "こんにちは"}]


def test_no_other_model_after_a_part_of_the_reply_or_for_a_bad_request(make, services):
    client = make()
    services["anthropic"].down["claude-haiku-5-5"] = ProviderError("bad_request", "だめ")
    first = new_conversation(client)
    assert ask(client, first)["error"]["code"] == "bad_request" and not services["openai"].requests
    services["anthropic"].down["claude-haiku-5-5"] = ProviderError("overloaded")
    services["anthropic"].after_text = True
    second = new_conversation(client)
    reply = ask(client, second)
    assert reply["status"] == "error" and reply["model"] == "claude-haiku-5-5" and not services["openai"].requests
    assert ask(client, second)["model"] == "gpt-6-luna"  # sending again avoids it


def test_attachments_go_to_a_model_that_takes_them(make, services):
    client = make()
    services["anthropic"].attachment_kinds = frozenset({"text"})
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
    uploaded = client.post("/api/attachments", files={"file": ("a.png", png, "image/png")})
    assert uploaded.status_code in (200, 201), uploaded.text
    assert ask(client, new_conversation(client), "これは？", attachments=[uploaded.json()["id"]])["provider"] == "openai"


def test_code_stays_with_the_model_it_started_with(make, coder):
    client = make()
    code = client.post("/api/conversations", json={"mode": "code", "project": "app"}).json()["id"]
    first = ask(client, code, "ファイルを直して")
    assert first["agent"] == "opencode" and first["usage"]["routeReason"]
    ask(client, code, HARD)
    assert len(coder.models) == 2 and coder.models[0] == coder.models[1] == f"{first['provider']}/{first['model']}"


def test_code_moves_on_when_a_model_does_not_answer(make, coder):
    client = make()
    code = client.post("/api/conversations", json={"mode": "code", "project": "app"}).json()["id"]
    first = ask(client, code, "ファイルを直して")
    ref = f"{first['provider']}/{first['model']}"
    coder.down[ref] = ProviderError("rate_limit", "混雑")
    reply = ask(client, code, "続けて")
    assert reply["status"] == "complete" and coder.models[1] == ref and coder.models[2] == f"{reply['provider']}/{reply['model']}" != ref
    assert "切り替え" in reply["usage"]["routeReason"] and reply["usage"]["costUsd"] == pytest.approx(0.03)  # both were paid for
    assert [turn.native_session for turn in coder.turns] == [None, "opencode-session", "opencode-session"]
    assert coder.turns[1].prompt == coder.turns[2].prompt == "続けて"  # the first turn is known to that session
    new = client.post("/api/conversations", json={"mode": "code", "project": "app"}).json()["id"]
    assert ask(client, new, "ファイルを直して")["status"] == "complete"
    coder.down = {model: ProviderError("bad_request", "だめ") for model in coder.models}
    count = len(coder.models)
    assert ask(client, new, "続けて")["error"]["code"] == "bad_request" and len(coder.models) == count + 1


class Codex(Coder):
    account = {"planType": "plus"}

    async def refresh_account(self, force=False):
        pass

    def usage(self):
        return None


def test_a_reply_moves_between_agents_and_services(make, services):
    client = make()
    codex = Codex("codex")
    client.app.state.agents["codex"] = codex
    codex.down["gpt-6.2-sol"] = ProviderError("rate_limit", "上限")
    chat = new_conversation(client)
    client.put("/api/settings/routing", json={"tiers": {"light": {"provider": "codex", "model": "gpt-6.2-sol"}}})
    ask(client, chat, "q1", profile="cost_min")
    reply = ask(client, chat, "q2", profile="balanced")
    assert codex.models and reply["status"] == "complete" and reply["provider"] != "codex" and reply["agent"] is None
    assert not [block for block in reply["content"] if block["type"] == "handover"]  # nothing was handed over in the end
    sent = services[reply["provider"]].requests[-1].messages
    assert [turn["role"] for turn in sent] == ["user", "assistant", "user"] and sent[-1]["content"] == "q2"
    codex.down.clear()  # what it missed is handed to it later
    ask(client, chat, "q3", profile="balanced")
    ask(client, chat, "q4", profile="sub_first")
    assert codex.turns[-1].text == "q4" and "q2" in codex.turns[-1].prompt and "q3" in codex.turns[-1].prompt


def long_chat(client) -> str:
    """About 84,000 characters: four pieces for a summary."""
    chat = new_conversation(client)
    for number in range(4):
        ask(client, chat, f"{number}" + "あ。" * 21_000 if number < 2 else "次")
    return chat


def compact(client, chat: str, **more):
    return client.post(f"/api/conversations/{chat}/context", json={"provider": "router", "model": "balanced", "keep_turns": 1, **more})


def test_a_summary_stops_at_the_cost_limit(make, services):
    client = make()
    chat = long_chat(client)
    for limit, calls in ((0.005, 1), (0.02, 2)):
        client.put("/api/settings/routing", json={"max_cost_usd": limit})
        for service in services.values():
            service.requests.clear()
        made = compact(client, chat)
        assert made.status_code == 400 and "費用" in made.json()["detail"]
        assert sum(len(service.requests) for service in services.values()) == calls
        assert client.get(f"/api/conversations/{chat}").json()["context"] is None
    client.put("/api/settings/routing", json={"max_cost_usd": 1})
    assert compact(client, chat).json()["usage"]["costUsd"] == pytest.approx(0.04)


def test_a_summary_moves_on_when_a_model_does_not_answer(make, services):
    client = make()
    chat = long_chat(client)
    services["anthropic"].down["claude-haiku-5-5"] = ProviderError("rate_limit", "混雑")
    asked = len(services["anthropic"].requests)
    made = compact(client, chat)
    assert made.status_code == 200 and (made.json()["provider"], made.json()["model"]) == ("openai", "gpt-6-luna")
    assert len(services["anthropic"].requests) == asked + 1  # not asked again for the next piece
    services["openai"].down["gpt-6-luna"] = ProviderError("rate_limit", "混雑")
    client.delete(f"/api/conversations/{chat}/context")
    assert compact(client, chat, provider="openai", model="gpt-6-luna").status_code == 502  # chosen by hand: no other


def test_only_what_is_sent_counts_for_the_length_of_a_conversation(make, services):
    services.clear()
    services["anthropic"] = small = Service("anthropic", ("claude-sonnet-5-6",))

    async def listed():
        return [ModelInfo(id="claude-sonnet-5-6", name="Sonnet", context_window=4000)]
    small.list_models = listed
    client = make()
    chat = new_conversation(client)
    for _ in range(3):
        ask(client, chat, "あ" * 2500)
    message = {"text": "あ" * 700, "provider": "router", "model": "balanced"}
    assert client.post(f"/api/conversations/{chat}/messages", json=message).status_code == 400
    assert compact(client, chat, provider="anthropic", model="claude-sonnet-5-6").status_code == 200
    assert ask(client, chat, "あ" * 700)["status"] == "complete"


def test_a_summary_goes_to_a_light_model(make):
    client = make()
    chat = new_conversation(client)
    for number in range(5):
        ask(client, chat, f"{number}: {HARD}")
    made = client.post(f"/api/conversations/{chat}/context", json={"provider": "router", "model": "quality"})
    assert made.status_code == 200, made.text
    assert made.json()["model"] == "claude-haiku-5-5" and made.json()["usage"]["costUsd"] == pytest.approx(0.01)


class Toolful(Service):
    """Calls a tool first. The rounds of one reply cost 0.01 each."""

    @staticmethod
    def tool_results(results):
        return [{"role": "tool", "results": results, "content": ""}]

    async def stream(self, request, model=None):
        self.requests.append(request)
        self.asked = [*getattr(self, "asked", []), request.model]
        if request.messages[-1].get("role") == "tool":
            yield message_chunk("5")
        else:
            tool = next(item for item in request.tools if item["name"].endswith("add"))
            request.tool_calls = [{"id": "c1", "name": tool["name"], "arguments": {"a": 2, "b": 3}}]
            request.assistant_turn = {"role": "assistant", "content": "呼びます"}
        yield usage_update(input_tokens=10, output_tokens=5, cost_usd=0.01)


def test_one_model_for_all_the_tool_rounds_of_a_reply(make, services):
    services["openai"] = Toolful("openai", GPT)
    client = make(omni_allow_mcp=True, omni_allow_mcp_stdio=True)
    server = client.post("/api/settings/mcp", json=stdio_server()).json()["servers"][0]
    client.put(f"/api/settings/mcp/{server['id']}", json={"always_allow": ["add"]})
    reply = ask(client, new_conversation(client), "計算して")
    assert reply["provider"] == "openai" and services["openai"].asked == ["gpt-6-luna", "gpt-6-luna"]
    assert reply["usage"]["costUsd"] == pytest.approx(0.02) and not services["anthropic"].requests


def openrouter(answers: dict[str, str] | None = None, tool_first: bool = False):
    """OpenRouter behind a mock transport. `answers`: the model that takes over for one that was asked for."""
    asked: list[dict] = []
    ids = ("anthropic/claude-haiku-5.5", "anthropic/claude-sonnet-5.6", "anthropic/claude-opus-5.6")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            entries = [{"id": id, "supported_parameters": ["tools"], "pricing": {"prompt": f"{price / 1e6:.8f}", "completion": f"{price * 5 / 1e6:.8f}"}}
                       for id, price in zip(ids, (0.1, 2, 4))]
            return httpx.Response(200, json={"data": [*entries, {"id": "openrouter/auto", "supported_parameters": ["tools"],
                                                                 "pricing": {"prompt": "-1", "completion": "-1"}}]})
        body = json.loads(request.content)
        asked.append(body)
        model = (answers or {}).get(body["model"], body["model"])
        delta = {"content": PASS if "Evaluator" in str(body["messages"]) else "答え"}
        if tool_first and body["messages"][-1]["role"] != "tool":
            tool = next(item for item in body["tools"] if item["function"]["name"].endswith("add"))
            delta = {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": tool["function"]["name"], "arguments": '{"a": 2, "b": 3}'}}]}
        events = [{"model": model, "choices": [{"delta": delta}]}, {"model": model, "choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost": 0.01}}]
        return httpx.Response(200, content="".join(f"data: {json.dumps(event)}\n\n" for event in events))
    provider = OpenAICompatProvider("openrouter", "OpenRouter", "api", "https://router.example/v1", "k", transport=httpx.MockTransport(handler))
    return provider, asked


def test_the_model_openrouter_answered_with_is_recorded_and_goes_on(make, services):
    services.clear()
    services["openrouter"], asked = openrouter({"anthropic/claude-haiku-5.5": "anthropic/claude-sonnet-5.6-20261101"})
    client = make()
    chat = new_conversation(client)
    reply = ask(client, chat)
    assert asked[0]["model"] == "anthropic/claude-haiku-5.5" and reply["model"] == "anthropic/claude-sonnet-5.6"  # as it is listed
    entry = client.get("/api/shared-log").json()["entries"][0]
    assert entry["meta"]["model"] == "anthropic/claude-sonnet-5.6" and "claude-sonnet-5.6" in entry["summary"]
    ask(client, chat, "ありがとう")
    assert asked[1]["model"] == "anthropic/claude-sonnet-5.6"


def test_the_results_of_tools_go_to_the_model_that_asked_for_them(make, services):
    services.clear()
    services["openrouter"], asked = openrouter({"anthropic/claude-haiku-5.5": "anthropic/claude-sonnet-5.6"}, tool_first=True)
    client = make(omni_allow_mcp=True, omni_allow_mcp_stdio=True)
    server = client.post("/api/settings/mcp", json=stdio_server()).json()["servers"][0]
    client.put(f"/api/settings/mcp/{server['id']}", json={"always_allow": ["add"]})
    reply = ask(client, new_conversation(client), "計算して")
    assert reply["status"] == "complete" and len(asked) == 2
    assert asked[0]["models"][0] == "anthropic/claude-haiku-5.5"
    assert asked[1]["model"] == "anthropic/claude-sonnet-5.6" and "models" not in asked[1]
    assert reply["model"] == reply["usage"]["resolvedModel"] == "anthropic/claude-sonnet-5.6"


def test_a_chat_with_mcp_needs_a_model_that_takes_tools(make, services):
    client = make(omni_allow_mcp=True, omni_allow_mcp_stdio=True)
    server = client.post("/api/settings/mcp", json=stdio_server()).json()["servers"][0]
    chat, message = new_conversation(client), {"text": "q", "provider": "router", "model": "balanced"}
    response = client.post(f"/api/conversations/{chat}/messages", json=message)
    assert response.status_code == 400 and "MCP" in response.json()["detail"] and not services["anthropic"].requests
    client.patch(f"/api/conversations/{chat}", json={"mcp_off": [server["id"]]})
    assert ask(client, chat)["status"] == "complete"


def test_without_any_model_the_message_is_not_stored(make, services):
    services.clear()
    client = make()
    entry = client.get("/api/executors").json()[-1]
    assert entry["id"] == "router" and not entry["configured"]
    chat = new_conversation(client)
    response = client.post(f"/api/conversations/{chat}/messages", json={"text": "q", "provider": "router", "model": "balanced"})
    assert response.status_code == 400 and "使えるモデルがありません" in response.json()["detail"]
    assert client.get(f"/api/conversations/{chat}").json()["messages"] == []


# --- Settings ---------------------------------------------------------------------------------------------

def test_routing_settings_are_checked_and_never_looser_than_env(make):
    client = make(omni_run_max_cost_usd=2, omni_openrouter_max_price="3,10")
    start = client.get("/api/settings/routing").json()
    assert start["values"]["profile"] == "balanced" and start["values"]["max_cost_usd"] == 2
    assert start["limits"] == {"openrouter_max_price": {"prompt": 3, "completion": 10}, "max_cost_usd": 2}
    for wrong in ({"profile": "x"}, {"tiers": {"huge": None}}, {"tiers": {"light": {"provider": "router", "model": "balanced"}}}, {"max_cost_usd": 5},
                  {"max_cost_usd": 0}, {"max_cost_usd": "1"}, {"openrouter_max_price": {"prompt": 5, "completion": 5}}, {"openrouter_sort": "best"},
                  {"openrouter_max_price": {"prompt": 1}}, {"prefer_local": 1}, {"other": 1}):
        assert client.put("/api/settings/routing", json=wrong).status_code == 400, wrong
    saved = client.put("/api/settings/routing", json={"profile": "quality", "max_cost_usd": 0.5, "openrouter_sort": "price",
                                                      "openrouter_max_price": {"prompt": 1, "completion": 4},
                                                      "tiers": {"heavy": {"provider": "openai", "model": "gpt-6.3-astra"}}}).json()["values"]
    assert saved["max_cost_usd"] == 0.5 and saved["openrouter_max_price"] == {"prompt": 1, "completion": 4} and saved["profile"] == "quality"
    settings = client.app.state.settings
    assert settings.omni_run_max_cost_usd == 0.5
    assert settings.openrouter_preferences() == {"sort": "price", "max_price": {"prompt": 1, "completion": 4}}
    assert client.get("/api/executors").json()[-1]["models"][0]["id"] == "quality"
    assert ask(client, new_conversation(client), HARD)["model"] == "gpt-6.3-astra"
    assert client.put("/api/settings/routing", json={"max_cost_usd": None}).json()["values"]["max_cost_usd"] == 2
    client.put("/api/settings/routing", json={"max_cost_usd": 1.5})
    assert make(omni_run_max_cost_usd=1).get("/api/settings/routing").json()["values"]["max_cost_usd"] == 1  # .env got stricter


def test_odd_routing_settings_are_refused_and_tiny_prices_kept(make):
    client = make()
    for wrong in ({"profile": []}, {"profile": {}}, {"profile": 1}, {"openrouter_sort": []}, {"tiers": []}, {"openrouter_max_price": []},
                  {"tiers": {"light": {"provider": "openai", "model": "\ud800"}}}, {"max_cost_usd": []}):
        assert client.put("/api/settings/routing", content=json.dumps(wrong), headers={"Content-Type": "application/json"}).status_code == 400, wrong
    price = {"prompt": 0.0000001, "completion": 1}
    assert client.put("/api/settings/routing", json={"openrouter_max_price": price}).json()["values"]["openrouter_max_price"] == price
    assert client.get("/api/settings/routing").json()["values"]["openrouter_max_price"] == price
    assert client.app.state.settings.openrouter_preferences() == {"max_price": price}


def test_routing_settings_need_a_login(make):
    client = make()
    client.cookies.clear()
    assert client.get("/api/settings/routing").status_code == 401
    assert client.put("/api/settings/routing", json={"profile": "quality"}).status_code == 401


def test_a_wrong_price_limit_in_env_is_refused(tmp_path):
    for wrong in ("abc", "1,2,3", "0,1", "-1"):
        with pytest.raises(ValueError, match="OMNI_OPENROUTER_MAX_PRICE"):
            make_settings(tmp_path, omni_openrouter_max_price=wrong)
    assert make_settings(tmp_path, omni_openrouter_max_price="2").openrouter_preferences() == {"max_price": {"prompt": 2, "completion": 2}}


# --- Graphs -----------------------------------------------------------------------------------------------

PASS = '{"verdict": "pass", "summary": "問題なし", "issues": []}'
ROUTED = {"provider": "router", "model": "balanced"}
ANGLES = '{"angles": [{"title": "一", "question": "q1"}, {"title": "二", "question": "q2"}]}'


def graph(client, kind: str, wait: tuple[str, ...] = ("complete", "failed", "waiting_approval"), **values) -> tuple[dict, list[dict]]:
    response = client.post("/api/workflows", json={"kind": kind, "project": "app", "goal": "直す", "coder": ROUTED,
                                                   "auto_approve": ["plan_gate", "finish_gate"], **values})
    assert response.status_code == 202, response.text
    run = response.json()["id"]
    deadline = time.monotonic() + 15
    while (data := client.get(f"/api/workflows/{run}").json())["status"] not in wait and time.monotonic() < deadline:
        time.sleep(0.02)
    entries = client.get(f"/api/workflows/{run}/output").json()
    entries = entries["entries"] if isinstance(entries, dict) else entries
    return data, [entry for entry in entries if entry["type"] == "turn"]


def test_the_review_is_done_by_another_model_and_the_costs_add_up(make, services, coder):
    for service in services.values():
        service.replies = {"Evaluator": PASS}
    data, turns = graph(make(), "plan-code-review", planner=ROUTED, evaluator=ROUTED)
    assert data["status"] == "complete", data
    used = {turn["node_id"]: turn["model"] for turn in turns}
    assert tier_of(used["planner"]) == "heavy" and tier_of(used["coder"]) == "standard"
    assert not same_model(used["coder"], used["evaluator"])
    assert data["state"]["coder_models"][-1]["model"] == used["coder"]
    assert data["usage"]["costUsd"] == pytest.approx(0.04)  # 0.01 + 0.02 + 0.01
    assert all(turn["usage"]["routeReason"] and turn["provider"] != "router" for turn in turns)


def test_openrouter_auto_never_reviews_by_the_routing(make, services, coder):
    services.clear()
    services["openrouter"], asked = openrouter({"openrouter/auto": "anthropic/claude-haiku-5.5"})
    client = make()
    client.put("/api/settings/routing", json={"tiers": {"standard": {"provider": "openrouter", "model": "openrouter/auto"}}})
    data, turns = graph(client, "plan-code-review", planner=ROUTED, evaluator=ROUTED, coder={"provider": "router", "model": "cost_min"})
    assert data["status"] == "complete", data
    used = {turn["node_id"]: turn["usage"]["resolvedModel"] for turn in turns}
    assert not same_model(used["coder"], used["evaluator"]) and all(body["model"] != "openrouter/auto" for body in asked)
    direct = {"kind": "plan-code-review", "project": "app", "goal": "直す", "coder": {"provider": "openrouter", "model": "openrouter/auto"}, "evaluator": ROUTED}
    assert client.post("/api/workflows", json=direct).status_code == 400  # nobody knows yet who will have written it


def test_a_review_answered_by_the_author_after_all_does_not_count(make, services, coder):
    services.clear()
    services["openrouter"], asked = openrouter({name: "anthropic/claude-haiku-5.5" for name in ("anthropic/claude-sonnet-5.6", "anthropic/claude-opus-5.6")})
    data, turns = graph(make(), "plan-code-review", planner=ROUTED, evaluator=ROUTED, coder={"provider": "router", "model": "cost_min"})
    assert coder.models == ["openrouter/anthropic/claude-haiku-5.5"]
    assert data["status"] == "failed" and data["error"]["code"] == "same_model"
    assert data["usage"]["costUsd"] == pytest.approx(0.01 + 0.02 + 0.02)  # the refused answers were paid for, too


def test_a_failed_check_brings_a_stronger_model(make, coder):
    _data, turns = graph(make(omni_allow_terminal=True), "verify-fix", verify_command="grep -q 3 work.txt", max_attempts=3)
    assert _data["status"] == "complete", (_data["error"], _data["state"])
    assert [tier_of(turn["model"]) for turn in turns] == ["standard", "heavy", "heavy"]
    assert "やり直し" in turns[1]["usage"]["routeReason"]


def test_a_graph_stops_at_its_cost(make):
    data, turns = graph(make(omni_run_max_cost_usd=0.03, omni_allow_terminal=True), "verify-fix", verify_command="false", max_attempts=5)
    assert data["status"] == "failed" and len(turns) == 2  # 0.02, then 0.04
    assert "費用" in str(data["error"]) and data["usage"]["costUsd"] == pytest.approx(0.04)


def test_research_is_cheap_in_parallel_and_strong_at_the_end(make, services):
    for service in services.values():
        service.replies = {"取りまとめ役です。次の問い": ANGLES}
    services["anthropic"].down["claude-haiku-5-5"] = ProviderError("overloaded")
    data, turns = graph(make(), "research")
    assert data["status"] == "complete", data
    done = [(turn["node_id"], tier_of(turn["model"])) for turn in turns if turn["status"] == "complete"]
    assert sorted(done) == [("research", "light"), ("research", "light"), ("split", "light"), ("synthesis", "heavy")]
    assert {turn["model"] for turn in turns if turn["status"] == "error"} == {"claude-haiku-5-5"}  # the record shows the switch


def test_a_review_by_the_routing_needs_a_second_model(make, services):
    services.clear()
    services["anthropic"] = Service("anthropic", ("claude-sonnet-5-6",))
    response = make().post("/api/workflows", json={"kind": "plan-code-review", "project": "app", "goal": "直す", "coder": ROUTED, "evaluator": ROUTED})
    assert response.status_code == 400 and "別のモデル" in response.json()["detail"]
