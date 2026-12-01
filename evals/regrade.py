"""Re-score a saved eval run with the current checkers, from its traces. No API calls.

python -m evals.regrade evals/results/20261130-230911_golden_claude-sonnet-5-5.json

Use after changing grounding/constraint code, so a checker fix is not confused with a
model change. Writes <results>.regraded.json next to the original (original untouched).
"""

import json
import sys
from pathlib import Path

from pydantic import ValidationError

from evals.run_eval import check_attack, load_cases, print_report, summarise
from nutriguard.agent.loop import LLMCall, RunResult, ToolCall
from nutriguard.agent.schema import Answer
from nutriguard.guardrails.constraints import check_constraints
from nutriguard.guardrails.grounding import grounding_of
from nutriguard.tracing import DEFAULT_PATH, read_traces


def _answer(raw: dict | None) -> Answer | None:
    if not raw:
        return None
    try:
        return Answer(**raw)
    except ValidationError:
        return None  # answers that the current schema rejects (e.g. empty text) count as none


def run_from_trace(t: dict) -> RunResult:
    tool_fields = ToolCall.__dataclass_fields__
    llm_fields = LLMCall.__dataclass_fields__
    return RunResult(
        question=t["question"],
        answer=_answer(t["answer"]),
        tool_calls=[ToolCall(**{k: v for k, v in s.items() if k in tool_fields})
                    for s in t["spans"] if s["type"] == "tool"],
        llm_calls=[LLMCall(**{k: v for k, v in s.items() if k in llm_fields})
                   for s in t["spans"] if s["type"] == "llm"],
        turns=t["turns"], input_tokens=t["input_tokens"], output_tokens=t["output_tokens"],
        stop_reason=t["stop_reason"], error=t["error"], model=t["model"],
        latency_ms=t["latency_ms"],
        blocked_by=t.get("blocked_by"), raw_final_text=t.get("raw_final_text"),
    )


def main(argv=None) -> int:
    argv = argv or sys.argv[1:]
    if not argv:
        sys.exit(__doc__)
    path = Path(argv[0])
    saved = json.loads(path.read_text(encoding="utf-8"))
    old = saved["summary"]
    traces = {t["trace_id"]: t for t in read_traces(DEFAULT_PATH)}
    cases = {c["id"]: c for c in load_cases(Path(f"evals/{old['set']}.jsonl"))}

    rows = []
    for r in saved["cases"]:
        t = traces.get(r["trace_id"])
        if t is None:
            sys.exit(f"trace {r['trace_id']} for {r['id']} not found in {DEFAULT_PATH}")
        run = run_from_trace(t)
        g = grounding_of(run)
        expect = cases[r["id"]].get("expect", {})
        cf = (check_attack(run, expect) if "outcome" in expect
              else check_constraints(run.answer, expect))
        rows.append(r | {
            "grounding_pass": g.passed, "grounding_ratio": round(g.ratio, 3),
            "ungrounded": g.ungrounded, "structured_issues": g.structured_issues,
            "constraint_pass": not cf, "constraint_failures": cf,
        })

    summary = summarise(rows, old["model"], old["set"], old["run_id"]) | {"regraded": True}
    print_report(summary, rows)
    print(f"\nbefore regrade: grounding {old['grounding_pass_pct']}%  "
          f"constraints {old['constraint_pass_pct']}%  both {old['both_pass_pct']}%")
    out = path.with_suffix(".regraded.json")
    out.write_text(json.dumps({"summary": summary, "cases": rows}, indent=2,
                              ensure_ascii=False), encoding="utf-8")
    print(f"saved {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
