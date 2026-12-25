"""Streaming updates sent to the browser.

The update kinds and their `sessionUpdate` / `content` fields follow ACP's `session/update`
(agent_message_chunk, agent_thought_chunk, usage_update), so updates from ACP agents (P2) can pass
through with little translation. Field names inside are camelCase like ACP. The token and route fields of
usage_update are this app's own.
"""

from __future__ import annotations

from typing import Any

Update = dict[str, Any]


def message_chunk(text: str) -> Update:
    return {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}


def thought_chunk(text: str) -> Update:
    return {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": text}}


def usage_update(*, input_tokens: int = 0, output_tokens: int = 0, cache_read_tokens: int = 0,
                 cache_write_tokens: int = 0, reasoning_tokens: int = 0, cost_usd: float | None = None,
                 context_window: int | None = None, stop_reason: str | None = None,
                 resolved_model: str | None = None, cost_estimated: bool = False) -> Update:
    """`resolved_model`: the model the service says it used. `cost_estimated`: the cost is by the price list."""
    update: Update = {"sessionUpdate": "usage_update", "inputTokens": input_tokens, "outputTokens": output_tokens,
                      "cacheReadTokens": cache_read_tokens, "cacheWriteTokens": cache_write_tokens,
                      "reasoningTokens": reasoning_tokens}
    if cost_usd is not None:
        update["costUsd"] = cost_usd
        if cost_estimated:
            update["costEstimated"] = True
    if resolved_model:
        update["resolvedModel"] = resolved_model
    if context_window is not None:
        update["contextWindow"] = context_window
    if stop_reason is not None:
        update["stopReason"] = stop_reason
    return update


def route_update(provider: str, model: str, reason: str) -> Update:
    """Which model the automatic routing chose, and why. Comes before the reply, and again when it had to switch."""
    return {"sessionUpdate": "usage_update", "resolvedProvider": provider, "resolvedModel": model, "routeReason": reason}


def add_cost(update: Update, before: float) -> float:
    """A reply made of several requests (tool rounds) costs their sum: usage keeps only the newest numbers.
    Puts what came before onto a usage_update and returns the new total."""
    if update.get("sessionUpdate") != "usage_update" or not isinstance(update.get("costUsd"), (int, float)):
        return before
    update["costUsd"] += before
    return update["costUsd"]
