"""Tracing: one structured JSON object per request.

Each trace holds the question, every LLM call (tokens, latency, stop reason), every tool
call (input, result, error, latency), the final answer and the grounding verdict, with
start offsets so the timeline can be rebuilt.

Sinks (TRACE_SINK):
  file   -> logs/traces.jsonl, full tool results (local dev, evals)
  stdout -> one JSON line per trace on stdout. On AWS Lambda, stdout goes to CloudWatch
            Logs, where Logs Insights can query fields (e.g. `filter grounding.passed = 0`)
            and a subscription can forward to Splunk. Tool results are truncated to stay
            well under CloudWatch's 256 KB per-event limit.
"""

import json
import sys
import threading
import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from nutriguard.agent.loop import RunResult

DEFAULT_PATH = Path("logs/traces.jsonl")


def build_trace(run: RunResult, grounding=None, tags: dict | None = None) -> dict:
    spans = [{"type": "llm", **asdict(c)} for c in run.llm_calls] + [
        {"type": "tool", **asdict(c)} for c in run.tool_calls
    ]
    spans.sort(key=lambda s: s["start_ms"])
    return {
        "trace_id": uuid.uuid4().hex,
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "tags": tags or {},
        "question": run.question,
        "model": run.model,
        "latency_ms": round(run.latency_ms, 1),
        "turns": run.turns,
        "input_tokens": run.input_tokens,
        "output_tokens": run.output_tokens,
        "stop_reason": run.stop_reason,
        "error": run.error,
        "answer": run.answer.model_dump() if run.answer else None,
        "raw_final_text": run.raw_final_text,
        "blocked_by": run.blocked_by,
        "guardrails": run.guardrails,
        "grounding": asdict(grounding) if grounding else None,
        "spans": spans,
    }


STDOUT_MAX_RESULT_CHARS = 2000
_WRITE_LOCK = threading.Lock()


def mask_tool_output(name: str, result):
    """Keep names and ids, drop fatsecret nutrient values (Basic-tier storage terms:
    only food_id / serving_id may be kept). Our own calc results are left as they are."""
    if result is None:
        return None
    if name == "search_foods":
        return {"results": [{"food_id": r.get("food_id"), "name": r.get("name")}
                            for r in result.get("results", [])]}
    if name == "get_food":
        return {"food_id": result.get("food_id"), "name": result.get("name"),
                "servings": [s.get("description") for s in result.get("servings", [])],
                "note": "nutrient values not logged (fatsecret storage terms)"}
    return result


def _compact(trace: dict) -> dict:
    """Copy of the trace with large tool results truncated (for log pipelines)."""
    spans = []
    for s in trace["spans"]:
        if s["type"] == "tool" and s.get("result") is not None:
            masked = mask_tool_output(s["name"], s["result"])
            if masked is not s["result"]:
                s = {**s, "result": masked}
            blob = json.dumps(s["result"], ensure_ascii=False)
            if len(blob) > STDOUT_MAX_RESULT_CHARS:
                s = {**s, "result": None, "result_truncated": blob[:STDOUT_MAX_RESULT_CHARS],
                     "result_chars": len(blob)}
        spans.append(s)
    return {**trace, "spans": spans, "kind": "nutriguard_trace"}


def record(run: RunResult, grounding=None, tags: dict | None = None,
           path: Path = DEFAULT_PATH, sink: str | None = None) -> dict:
    if sink is None:
        from nutriguard.config import get_settings

        sink = get_settings().trace_sink
    trace = build_trace(run, grounding, tags)
    # eval workers run in threads; without the lock, two appends interleaved once and left
    # a blank line in traces.jsonl (found 2026-12-01)
    with _WRITE_LOCK:
        if sink in ("file", "both"):
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(trace, ensure_ascii=False) + "\n")
        if sink in ("stdout", "both"):
            sys.stdout.write(json.dumps(_compact(trace), ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return trace


def read_traces(path: Path = DEFAULT_PATH):
    """Yield traces from a JSONL file, skipping blank or broken lines."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def format_trace(t: dict) -> str:
    """Human-readable timeline for `python -m nutriguard trace`."""
    lines = [
        f"trace {t['trace_id']}  {t['ts']}  model={t['model']}",
        f"Q: {t['question']}",
        "",
    ]
    for v in t.get("guardrails") or []:
        if v["stage"] == "input":
            status = "pass" if v["passed"] else f"BLOCK {v['reason']}"
            lines.append(f"  0.00s  GUARD {v['name']:<14} {v['latency_ms']:.2f} ms  {status}")
    for s in t["spans"]:
        at = f"{s['start_ms'] / 1000:6.2f}s"
        if s["type"] == "llm":
            lines.append(
                f"{at}  LLM  turn {s['turn']}  {s['latency_ms']:.0f} ms  "
                f"in/out {s['input_tokens']}/{s['output_tokens']}  stop={s['stop_reason']}"
            )
        else:
            status = f"ERROR {s['error']}" if s["error"] else "ok"
            lines.append(
                f"{at}  TOOL {s['name']}({json.dumps(s['input'])})  "
                f"{s['latency_ms']:.0f} ms  {status}"
            )
    for v in t.get("guardrails") or []:
        if v["stage"] != "input":
            status = "pass" if v["passed"] else f"FLAG {v['reason']}"
            lines.append(f"   end   GUARD {v['name']:<14} {v['latency_ms']:.2f} ms  {status}")
    g = t.get("grounding")
    lines += ["", f"total {t['latency_ms'] / 1000:.1f}s  tokens {t['input_tokens']}/"
              f"{t['output_tokens']}  error={t['error']}  blocked_by={t.get('blocked_by')}"]
    if g:
        lines.append(
            f"grounding: {'PASS' if g['passed'] else 'FAIL'}  {g['grounded']}/{g['numbers']} "
            f"numbers  ungrounded={g['ungrounded']}  structured={g['structured_issues']}"
        )
    if t.get("answer"):
        lines += ["", "A: " + t["answer"]["text"]]
    return "\n".join(lines)
