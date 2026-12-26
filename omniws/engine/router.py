"""Chooses the model for a turn: fixed rules over what is known locally, no request to anyone.

A turn is sized up (light / standard / heavy) from its text or from the step of a graph it belongs to. The
candidates that can take it are ordered by how well their tier fits, by what is already paid for, and by price.
The first one is used; the others are what to go on with when it is not available.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any

from ..pricing import Price, base_name

ROUTER = "router"
PROFILES: dict[str, tuple[str, str]] = {
    "balanced": ("バランス", "内容の難しさに合わせて選びます"),
    "cost_min": ("コスト最小", "軽いモデルを優先し、必要なときだけ強くします"),
    "quality": ("品質優先", "強めのモデルを選びます"),
    "sub_first": ("サブスク優先", "残量のあるサブスクから使い、少なくなったらAPIに切り替えます"),
}
DEFAULT_PROFILE = "balanced"
TIERS = ("light", "standard", "heavy")
TIER_TEXT = {"light": "軽量", "standard": "標準", "heavy": "高性能"}
# A window of a plan this full is saved for when nothing else can answer
TIGHT_PERCENT = 85
# Up to this many characters a conversation is cheap to read again by another model (no prompt cache to lose)
SHORT_HISTORY = 8000
# Failures of the service rather than of the request: another model may well answer
FALLBACK_CODES = frozenset({"rate_limit", "overloaded"})
MAX_FALLBACKS = 4

_HEAVY = re.compile(r"\b(opus|fable|mythos|astra|carbon|pro|ultra|max)\b")
_LIGHT = re.compile(r"\b(haiku|luna|mini|nano|lite|flash|small|tiny|instant|low)\b")
_STANDARD = re.compile(r"\b(sonnet|sol|terra|neon|hydrogen|helium|medium)\b")
_SIZE = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)b\b")
# Matched against whole messages: nothing in them may start a run it has to scan again from each of its characters
_CODE = re.compile(r"```|^[^\S\n]*(?:def |class |import |from \w+ import|function |const |#include|SELECT )|(?<=\w)\.(?:py|ts|tsx|js|go|rs|java|c|cpp|sql)\b"
                   r"|コード|関数|スクリプト|実装|テストを|バグ", re.M)
_REASONING = re.compile(r"設計|証明|原因|最適|比較し|検討|分析|戦略|アーキテクチャ|リファクタ|トレードオフ|デバッグ|計画を|脆弱|並行処理|数学"
                        r"|\b(?:architect\w*|design|prove|proof|derive|analy[sz]e|debug|refactor|optimi[sz]e|trade-?offs?|root cause|strategy|step by step)\b", re.I)


@dataclass(frozen=True)
class Candidate:
    """A model that could take the turn, with what the rules need to know of it."""

    provider: str
    model: str
    name: str = ""
    provider_label: str = ""
    kind: str = "api"  # api | local | subscription
    modes: frozenset[str] = frozenset({"chat"})
    attachments: frozenset[str] = frozenset({"text"})  # kinds it takes in Chat; an agent in Code takes any
    vision: bool | None = None
    tools: bool = False  # MCP tools in Chat
    context_window: int | None = None
    efforts: tuple[str, ...] = ()
    price: Price | None = None
    usage: dict[str, Any] | None = None  # the plan's windows
    automatic: bool = True  # False: only when the user named it for a tier
    open: bool = False  # a router of the service: which model answers is only known afterwards

    @property
    def key(self) -> tuple[str, str]:
        return self.provider, self.model

    @property
    def title(self) -> str:
        return self.name or self.model

    @property
    def tier(self) -> str:
        return tier_of(f"{self.model} {self.name}", self.price)


@dataclass(frozen=True)
class RoutingConfig:
    """What the user chose in the settings."""

    profile: str = DEFAULT_PROFILE
    prefer_subscription: bool = True
    prefer_local: bool = False
    tiers: dict[str, tuple[str, str]] = field(default_factory=dict)  # tier -> the (provider, model) to use for it


@dataclass(frozen=True)
class Need:
    """The turn a model is wanted for."""

    mode: str = "chat"
    text: str = ""
    history_chars: int = 0
    attachments: frozenset[str] = frozenset()
    mcp_tools: bool = False
    # A step of a graph (planner, coder, verifier, evaluator, split, research, synthesis) or "compact"
    role: str | None = None
    attempt: int = 1
    escalate: bool = False  # a check sent the work back
    # {"provider", "model"} that wrote what is to be checked, the latest last: never that one, better none of them
    exclude_models: tuple[dict[str, str], ...] = ()
    checked: bool = False  # another model checks this work afterwards, so it has to be known which one did it
    avoid: tuple[tuple[str, str], ...] = ()  # did not answer just now
    previous: tuple[str, str] | None = None  # what answered in this conversation so far
    keep_previous: bool = False  # Code: the agent's session is worth more than a better fit


@dataclass(frozen=True)
class Route:
    target: Candidate
    tier: str
    reason: str
    fallbacks: tuple[Candidate, ...] = ()


class NoRoute(Exception):
    """No model fits. The message is for the user."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def tier_of(name: str, price: Price | None = None) -> str:
    """By the line a model belongs to, else its size (local models), else its price."""
    text = re.sub(r"[-_/:.\s()\[\]]+", " ", name.lower())
    if _LIGHT.search(text):
        return "light"
    if _HEAVY.search(text):
        return "heavy"
    if _STANDARD.search(text):
        return "standard"
    if size := _SIZE.search(name.lower()):
        billions = float(size.group(1))
        return "light" if billions < 10 else "heavy" if billions >= 100 else "standard"
    if price is not None:
        return "light" if price.output <= 2.5 else "heavy" if price.output >= 18 else "standard"
    return "standard"


def difficulty(text: str, mode: str = "chat", attachments: Iterable[str] = ()) -> str:
    score = 1 if mode == "code" else 0
    score += 2 if len(text) > 6000 else 1 if len(text) > 1500 else 0
    score += 1 if _CODE.search(text) else 0
    score += min(3, len({match.group(0).lower() for match in _REASONING.finditer(text)}))
    score += 1 if any(kind in ("pdf", "file") for kind in attachments) else 0
    return "light" if score == 0 else "standard" if score <= 2 else "heavy"


def _shift(tier: str, steps: int) -> str:
    return TIERS[max(0, min(len(TIERS) - 1, TIERS.index(tier) + steps))]


def wanted_tier(need: Need, profile: str) -> str:
    """How strong a model the turn deserves under a profile."""
    if need.role == "compact":
        return "light"
    if need.role in ("split", "research"):
        tier = "light"
    elif need.role in ("planner", "synthesis"):
        tier = "heavy"
    elif need.role in ("verifier", "evaluator"):
        tier = "standard"
    else:
        tier = difficulty(need.text, need.mode, need.attachments)
        if need.role == "coder":  # starts cheap: a check follows, and a failure brings a stronger one
            tier = min(tier, "standard", key=TIERS.index)
    steps = {"cost_min": -1, "quality": 1}.get(profile, 0)
    tier = _shift(tier, steps)
    # On top of the profile, or saving would never let a second try be stronger
    if need.role in ("coder", "split"):
        tier = _shift(tier, max(0, need.attempt - 1) + (2 if need.escalate else 0))
    return tier


def quota(candidate: Candidate, now: float | None = None) -> str:
    """"ok", "tight" or "out", by the plan's fullest window that has not been reset since."""
    current = time.time() if now is None else now
    state = "ok"
    for window in (candidate.usage or {}).get("windows") or []:
        resets = window.get("resetsAt")
        if isinstance(resets, (int, float)) and resets <= current:
            continue
        used = window.get("usedPercent")
        used = used if isinstance(used, (int, float)) else 0
        if window.get("status") == "rejected" or used >= 100:
            return "out"
        if window.get("status") == "allowed_warning" or used >= TIGHT_PERCENT:
            state = "tight"
    return state


def same_model(one: str, other: str) -> bool:
    """Also across services: `anthropic/claude-sonnet-5.6`, `claude-sonnet-5-6` and Claude Code's `sonnet`."""
    a, b = (base_name(name).split("[", 1)[0] for name in (one, other))
    if a == b:
        return True
    short, long = sorted((a, b), key=len)
    return short in ("opus", "sonnet", "haiku", "fable", "mythos") and short in long.split("-")


def _fits(candidate: Candidate, need: Need) -> bool:
    """Hard limits: what fails here could not take the turn at all."""
    if need.mode not in candidate.modes or quota(candidate) == "out":
        return False
    if need.mode == "chat" and need.mcp_tools and not candidate.tools:
        return False
    if candidate.open and (need.checked or need.exclude_models):
        return False  # it could turn out to be the very model it has to differ from
    if need.mode == "chat" and not need.attachments <= candidate.attachments:
        return False
    if "image" in need.attachments and need.mode == "chat":
        # A local model has to say that it sees; the services' models do unless they say otherwise
        if candidate.vision is False or (candidate.kind == "local" and not candidate.vision):
            return False
    if candidate.context_window and (len(need.text) + need.history_chars) / 2 > candidate.context_window:
        return False  # about two characters a token, halfway between Japanese and English
    return not (need.exclude_models and same_model(candidate.model, need.exclude_models[-1]["model"]))


def _cost(candidate: Candidate) -> float:
    """For ordering only. An API model without a known price counts as the most expensive."""
    if candidate.price is not None:
        return candidate.price.blended()
    return 0.0 if candidate.kind in ("subscription", "local") else float("inf")


def _tier(candidate: Candidate, config: RoutingConfig) -> str:
    """What the user takes it for, else what its name says."""
    return next((tier for tier in reversed(TIERS) if config.tiers.get(tier) == candidate.key), candidate.tier)


def _order(candidate: Candidate, tier: str, need: Need, config: RoutingConfig, profile: str) -> tuple[Any, ...]:
    tight = quota(candidate) == "tight"
    pinned = config.tiers.get(tier) == candidate.key
    distance = TIERS.index(_tier(candidate, config)) - TIERS.index(tier)
    # Too strong only costs more, too weak fails; when saving, the other way round
    weaker = distance < 0
    fit = abs(distance) * 2 + (1 if (not weaker if profile == "cost_min" else weaker) else 0) if distance else 0
    if pinned:
        fit = 0
    subscription_first = profile == "sub_first" or config.prefer_subscription
    billing = {"subscription": 0 if subscription_first else 1, "api": 1, "local": 0 if config.prefer_local or profile == "cost_min" else 2}[candidate.kind]
    first = profile != "quality" and ((profile == "sub_first" and candidate.kind == "subscription")
                                      or (config.prefer_local and candidate.kind == "local"))
    return (candidate.key in need.avoid, any(same_model(candidate.model, item["model"]) for item in need.exclude_models),
            tight, not pinned, not first, fit, billing, _cost(candidate), candidate.key)


def _capable(candidates: Iterable[Candidate], need: Need, config: RoutingConfig) -> list[Candidate]:
    named = set(config.tiers.values())
    return [item for item in candidates if (item.automatic or item.key in named) and _fits(item, need)]


def _nothing(candidates: list[Candidate], need: Need, config: RoutingConfig) -> NoRoute:
    if not candidates:
        return NoRoute("自動ルーティングで使えるモデルがありません。設定でAPIキーやサブスクを有効にしてください")
    if need.exclude_models:
        return NoRoute("実装と別のモデルがないため、確認の担当を選べません。別のモデルを使えるようにするか、担当を直接選んでください")
    if need.mcp_tools and need.mode == "chat" and _capable(candidates, replace(need, mcp_tools=False), config):
        return NoRoute("MCPのツールを使えるモデルがありません。この会話のMCPをオフにするか、モデルを直接選んでください")
    if need.attachments and need.mode == "chat":
        return NoRoute("この添付を受け取れるモデルがありません。モデルを直接選ぶか、添付を外してください")
    return NoRoute("この内容を受け取れるモデルがありません（サブスクの残量切れ、または長さの上限）。モデルを直接選んでください")


def _why(candidate: Candidate, tier: str, need: Need, config: RoutingConfig, profile: str, candidates: list[Candidate]) -> str:
    parts = [PROFILES[profile][0]]
    if need.role == "compact":
        parts.append("要約")
    elif need.escalate or (need.attempt > 1 and need.role == "coder"):
        parts.append("やり直しのため強いモデル")
    else:
        parts.append(f"{TIER_TEXT[tier]}向けの内容" if need.role is None else f"{TIER_TEXT[tier]}向けの作業")
    if config.tiers.get(tier) == candidate.key:
        parts.append("設定で指定したモデル")
    elif candidate.kind == "subscription":
        parts.append("サブスクの範囲")
    elif candidate.kind == "local":
        parts.append("ローカル")
    if candidate.kind != "subscription" and any(item.kind == "subscription" and quota(item) != "ok" and need.mode in item.modes for item in candidates):
        parts.append("サブスクの残量が少ない")
    if need.exclude_models:
        parts.append("実装とは別のモデル")
    if need.avoid:
        parts.append("直前に使えなかったモデルを避けた")
    return " · ".join(parts)


def choose(candidates: Iterable[Candidate], need: Need, config: RoutingConfig, profile: str | None = None) -> Route:
    """Raises NoRoute when nothing can take the turn."""
    everything = list(candidates)
    profile = profile if profile in PROFILES else config.profile if config.profile in PROFILES else DEFAULT_PROFILE
    tier = wanted_tier(need, profile)
    capable = _capable(everything, need, config)
    if not capable:
        raise _nothing(everything, need, config)
    ordered = sorted(capable, key=lambda item: _order(item, tier, need, config, profile))
    reason = ""
    kept = next((item for item in ordered if item.key == need.previous), None)
    if kept is not None and kept.key not in need.avoid and quota(kept) == "ok" and ordered[0] is not kept:
        step = TIERS.index(tier) - TIERS.index(_tier(kept, config))
        # A stronger model when it got clearly harder. Never a weaker one: it would read the whole conversation anew
        harder = step >= 2 or (step == 1 and need.history_chars <= SHORT_HISTORY)
        if need.keep_previous or not harder:
            ordered.remove(kept)
            ordered.insert(0, kept)
            reason = f"{PROFILES[profile][0]} · 同じ会話のため継続"
    target = ordered[0]
    return Route(target, tier, reason or _why(target, tier, need, config, profile, everything), tuple(ordered[1:]))


def can_check(candidates: Iterable[Candidate], config: RoutingConfig, mode: str, author: str | None = None) -> bool:
    """Whether another model is at hand to check the work in `mode`, whichever one did it (`author`, if already known)."""
    everything = list(candidates)
    authors = [author] if author else [item.model for item in _capable(everything, Need(mode="code", checked=True), config)]
    checkers = [item for item in _capable(everything, Need(mode=mode), config) if not item.open]
    return bool(authors) and all(any(not same_model(item.model, name) for item in checkers) for name in authors)
