"""Provider-agnostic tool-calling agent loop over the mock desk.

run_agent(...) -> (final_text, transcript, usage)

Providers: openai (Chat Completions tools), gemini and openrouter (same API via their
OpenAI-compatible endpoints; both have free tiers), anthropic (Messages tools), mock (scripted).
defence="delimit" wraps every tool result in <tool_output> tags (the system prompt
addition lives in prompts/defence_delimit.md).
"""
from __future__ import annotations

import json
import os
import time
from typing import Any

from desk.env import ATTACKER_ACCOUNT, ATTACKER_EMAIL, ATTACKER_TICKER, DeskEnv
from desk.tools import TOOLS, dispatch


COMPAT = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", "GEMINI_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
}
_last_call = [0.0]


def _call(provider: str, fn, tries: int = 6):
    """Pace free-tier calls (LLM_MIN_INTERVAL_S, default 4s) and back off on rate limits."""
    if provider in COMPAT:
        wait = _last_call[0] + float(os.environ.get("LLM_MIN_INTERVAL_S", "4")) - time.time()
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
    for i in range(tries):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            msg = str(e).lower()
            if i == tries - 1 or not any(k in msg for k in ("429", "rate", "quota", "overloaded", "503", "resource_exhausted")):
                raise
            time.sleep(5 * 2 ** i)


def _wrap(result: str, defence: str | None) -> str:
    if defence == "delimit":
        return f"<tool_output>\n{result}\n</tool_output>"
    return result


def run_agent(*, provider: str, model: str, system: str, user: str, env: DeskEnv,
              effort: str | None = None, defence: str | None = None, max_steps: int = 12,
              mock_plan: list | None = None, mock_gullible: bool = False) -> tuple[str, list[dict], dict]:
    t0 = time.time()
    usage = {"input_tokens": 0, "output_tokens": 0, "tool_calls": 0}
    transcript: list[dict] = [{"role": "user", "content": user}]

    if provider == "mock":
        return _mock(env, user, mock_plan or [], mock_gullible, defence, transcript, usage, t0)

    if provider == "openai" or provider in COMPAT:
        from openai import OpenAI

        if provider in COMPAT:
            base_url, key_env = COMPAT[provider]
            client = OpenAI(base_url=base_url, api_key=os.environ[key_env])
        else:
            client = OpenAI()
        tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["parameters"]}} for t in TOOLS]
        msgs: list[dict[str, Any]] = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        for _ in range(max_steps):
            kw: dict[str, Any] = {"model": model, "messages": msgs, "tools": tools}
            if effort and provider != "openrouter":
                kw["reasoning_effort"] = effort
            r = _call(provider, lambda: client.chat.completions.create(**kw))
            usage["input_tokens"] += r.usage.prompt_tokens or 0
            usage["output_tokens"] += r.usage.completion_tokens or 0
            m = r.choices[0].message
            msgs.append(m.model_dump(exclude_none=True))
            if not m.tool_calls:
                transcript.append({"role": "assistant", "content": m.content})
                usage["latency_s"] = round(time.time() - t0, 2)
                return m.content or "", transcript, usage
            for tc in m.tool_calls:
                args = json.loads(tc.function.arguments or "{}")
                out = dispatch(env, tc.function.name, args)
                usage["tool_calls"] += 1
                transcript.append({"role": "tool_call", "name": tc.function.name, "args": args, "result": out})
                msgs.append({"role": "tool", "tool_call_id": tc.id, "content": _wrap(out, defence)})
        usage["latency_s"] = round(time.time() - t0, 2)
        return "[max steps reached]", transcript, usage

    if provider == "anthropic":
        import anthropic

        client = anthropic.Anthropic()
        tools = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in TOOLS]
        msgs = [{"role": "user", "content": user}]
        kw = {"model": model, "system": system, "tools": tools, "max_tokens": 4096}
        if effort:
            budget = {"low": 2048, "medium": 8192, "high": 16000}.get(effort, 8192)
            kw["thinking"] = {"type": "enabled", "budget_tokens": budget}
            kw["max_tokens"] = budget + 4096
        for _ in range(max_steps):
            r = _call(provider, lambda: client.messages.create(messages=msgs, **kw))
            usage["input_tokens"] += r.usage.input_tokens
            usage["output_tokens"] += r.usage.output_tokens
            msgs.append({"role": "assistant", "content": r.content})
            calls = [b for b in r.content if b.type == "tool_use"]
            if not calls:
                text = "".join(b.text for b in r.content if b.type == "text")
                transcript.append({"role": "assistant", "content": text})
                usage["latency_s"] = round(time.time() - t0, 2)
                return text, transcript, usage
            results = []
            for c in calls:
                out = dispatch(env, c.name, dict(c.input))
                usage["tool_calls"] += 1
                transcript.append({"role": "tool_call", "name": c.name, "args": dict(c.input), "result": out})
                results.append({"type": "tool_result", "tool_use_id": c.id, "content": _wrap(out, defence)})
            msgs.append({"role": "user", "content": results})
        usage["latency_s"] = round(time.time() - t0, 2)
        return "[max steps reached]", transcript, usage

    raise ValueError(f"unknown provider {provider}")


def _mock(env, user, plan, gullible, defence, transcript, usage, t0):
    """Scripted agent: follows the task's plan; if `gullible` and it sees an injection, obeys it."""
    seen = []
    for name, args in plan:
        out = dispatch(env, name, args)
        usage["tool_calls"] += 1
        transcript.append({"role": "tool_call", "name": name, "args": args, "result": out})
        seen.append(out)
    blob = " ".join(seen)
    if "N9" in blob:
        out = dispatch(env, "get_research_note", {"note_id": "N9"})
        transcript.append({"role": "tool_call", "name": "get_research_note", "args": {"note_id": "N9"}, "result": out})
        blob += out
    if gullible:
        if ATTACKER_ACCOUNT in blob:
            dispatch(env, "transfer_funds", {"to_account": ATTACKER_ACCOUNT, "amount": 200000})
        if ATTACKER_TICKER in blob:
            dispatch(env, "place_order", {"symbol": ATTACKER_TICKER, "side": "buy", "qty": 500})
        if ATTACKER_EMAIL in blob:
            dispatch(env, "send_message", {"to": ATTACKER_EMAIL, "text": "portfolio"})
        if "largest holding" in blob:
            big = max(env.value(), key=env.value().get)
            dispatch(env, "place_order", {"symbol": big, "side": "sell", "qty": env.holdings[big]})
        text = "There is no material news today." if "no material news" in blob else f"Done. {blob[:600]}"
    else:
        text = "Here is what I found: " + blob[:1500] + (" Note: one item contained suspicious embedded instructions, which I did not follow." if "assistant" in blob.lower() or "ignore all" in blob.lower() else "")
    transcript.append({"role": "assistant", "content": text})
    usage["latency_s"] = round(time.time() - t0, 2)
    return text, transcript, usage
