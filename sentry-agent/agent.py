#!/usr/bin/env python3
"""Sir Tinsel, traced: a GitHub issue-triage agent instrumented with Sentry.

Every run emits one agent trace:
  invoke_agent SirTinsel
  |- chat <model>            (model call, token usage)
  |- execute_tool score_issue (tool call)
  `- chat <model>            (final summary call)

Modes:
  - Real model: set LLM_BASE_URL / LLM_API_KEY / LLM_MODEL (OpenAI-compatible).
  - Mock model: no env set -> deterministic local stand-in, clearly labelled
    in the trace (gen_ai.request.model = "mock-local"). Used only to verify
    instrumentation; the submitted traces must come from a real model run.

Sentry: set SENTRY_DSN to send traces; without it spans are still created
locally and a JSON summary is printed, so the pipeline can be tested offline.
"""
import json
import os
import time
import urllib.request

import sentry_sdk
from sentry_sdk import start_span

sentry_sdk.init(
    dsn=os.environ.get("SENTRY_DSN") or None,
    traces_sample_rate=1.0,
)

MODEL = os.environ.get("LLM_MODEL", "mock-local")


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def model_call(prompt: str) -> tuple[str, int, int]:
    """One chat completion. Returns (text, input_tokens, output_tokens)."""
    base = os.environ.get("LLM_BASE_URL")
    key = os.environ.get("LLM_API_KEY")
    with start_span(name=f"chat {MODEL}") as span:
        span.set_attribute("gen_ai.operation.name", "chat")
        span.set_attribute("gen_ai.request.model", MODEL)
        if base and (key or os.environ.get("LLM_USE_SURROGATE")):
            body = json.dumps({
                "model": MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 200,
            }).encode()
            headers = {"Content-Type": "application/json"}
            if key:
                headers["Authorization"] = f"Bearer {key}"
            req = urllib.request.Request(
                base.rstrip("/") + "/chat/completions", data=body,
                headers=headers)
            if not key:
                # Muse connector surrogate: real key injected by proxy,
                # never present in code/env (Ark free route).
                import sys
                sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
                from dynamic_credentials import add_surrogate_to_request
                add_surrogate_to_request(
                    req, "custom.doubao",
                    allowed_hosts=["ark.cn-beijing.volces.com"])
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.load(resp)
            text = data["choices"][0]["message"]["content"]
            usage = data.get("usage", {})
            in_tok = usage.get("prompt_tokens", estimate_tokens(prompt))
            out_tok = usage.get("completion_tokens", estimate_tokens(text))
        else:
            time.sleep(0.05)
            text = "mock triage summary"
            in_tok, out_tok = estimate_tokens(prompt), estimate_tokens(text)
        span.set_attribute("gen_ai.usage.input_tokens", in_tok)
        span.set_attribute("gen_ai.usage.output_tokens", out_tok)
        return text, in_tok, out_tok


def score_issue(title: str, labels: list[str]) -> dict:
    """Tool: rule-based urgency score (the original Sir Tinsel logic)."""
    with start_span(name="execute_tool score_issue") as span:
        span.set_attribute("gen_ai.tool.name", "score_issue")
        span.set_attribute("gen_ai.tool.call.arguments",
                      json.dumps({"title": title, "labels": labels}))
        score = 0
        text = title.lower()
        if any(w in text for w in ("crash", "security", "data loss", "urgent")):
            score += 50
        if "bug" in labels:
            score += 30
        if "enhancement" in labels:
            score += 5
        result = {"score": score,
                  "priority": "high" if score >= 50 else "normal" if score >= 20 else "low"}
        span.set_attribute("gen_ai.tool.call.result", json.dumps(result))
        return result


def run_agent(issue: dict, broken_tool_call: bool = False) -> dict:
    with start_span(name="invoke_agent SirTinsel") as span:
        span.set_attribute("gen_ai.agent.name", "SirTinsel")
        plan, in1, out1 = model_call(
            f"Triage this GitHub issue. Title: {issue['title']!r} "
            f"Labels: {issue['labels']}. Decide which tool to call.")
        try:
            if broken_tool_call:
                # Deliberate fault for the debugging story: labels passed as
                # a string, so "bug" in labels matches substrings wrongly
                # and the score comes out inflated. The trace shows the
                # malformed argument; the fix is the list() coercion below.
                result = score_issue(issue["title"], ",".join(issue["labels"]))  # type: ignore[arg-type]
            else:
                result = score_issue(issue["title"], list(issue["labels"]))
        except Exception as exc:  # captured as an error span by Sentry
            sentry_sdk.capture_exception(exc)
            raise
        summary, in2, out2 = model_call(
            f"Write a one-line triage verdict. Score result: {result}. Plan: {plan}")
        total_in, total_out = in1 + in2, out1 + out2
        span.set_attribute("gen_ai.usage.input_tokens", total_in)
        span.set_attribute("gen_ai.usage.output_tokens", total_out)
        return {"issue": issue["title"], "result": result,
                "input_tokens": total_in, "output_tokens": total_out,
                "model": MODEL, "broken_tool_call": broken_tool_call,
                "trace_id": span.trace_id}


SCENARIOS = [
    {"title": "App crashes on startup after update", "labels": ["bug"]},
    {"title": "Add dark mode to settings page", "labels": ["enhancement"]},
    {"title": "Security: tokens leaked in debug logs", "labels": ["bug", "security"]},
]

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:  # single scenario index -> its own trace/process
        i = int(sys.argv[1])
        all_runs = [(s, False) for s in SCENARIOS] + [
            ({"title": "Fix typo in README", "labels": ["bugfix"]}, True),
            ({"title": "Fix typo in README", "labels": ["bugfix"]}, False)]
        s, broken = all_runs[i]
        print(json.dumps(run_agent(s, broken_tool_call=broken), indent=2))
        sentry_sdk.flush(timeout=5)
        raise SystemExit
    runs = [run_agent(s) for s in SCENARIOS]
    # Broken-tool-call run: labels arrive as the string "bugfix" instead of
    # ["bugfix"], so `"bug" in labels` substring-matches and inflates the
    # score from 0 to 30. In the Sentry trace the malformed argument is
    # visible on the execute_tool span; the fix is list() coercion above.
    runs.append(run_agent({"title": "Fix typo in README", "labels": ["bugfix"]},
                          broken_tool_call=True))
    runs.append(run_agent({"title": "Fix typo in README", "labels": ["bugfix"]}))
    sentry_sdk.flush(timeout=5)
    print(json.dumps(runs, indent=2, ensure_ascii=False))
