"""Run the agent on a JSONL eval set and score it.

python -m evals.run_eval                          # golden set, AGENT_MODEL
python -m evals.run_eval --model claude-sonnet-5-5 --limit 5
python -m evals.run_eval --ids g001,g003

Prints a summary and saves evals/results/<date>_<set>_<model>.json (summary + per case).
Every case is also written to logs/traces.jsonl, tagged with the eval run id.
"""

import argparse
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from evals.codehash import code_hash
from nutriguard import tracing
from nutriguard.__main__ import build
from nutriguard.agent import run_agent
from nutriguard.agent.tools import Toolbox
from nutriguard.guardrails.constraints import check_constraints
from nutriguard.guardrails.grounding import check_grounding
from nutriguard.guardrails.pipeline import run_guarded

# USD per 1M tokens (input, output), Claude API list prices. Estimate only.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}

RESULTS_DIR = Path("evals/results")


def load_cases(path: Path) -> list[dict]:
    cases = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("//"):
            continue
        try:
            cases.append(json.loads(line))
        except json.JSONDecodeError as e:
            sys.exit(f"{path}:{n}: invalid JSON: {e}")
    ids = [c["id"] for c in cases]
    if len(ids) != len(set(ids)):
        sys.exit(f"duplicate ids in {path}")
    return cases


def cost_usd(model: str, tin: int, tout: int) -> float | None:
    p = PRICES.get(model)
    return None if p is None else (tin * p[0] + tout * p[1]) / 1_000_000


def pct(n: int, d: int) -> float | None:
    return None if d == 0 else round(100 * n / d, 1)


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[int(q) - 1]


class InjectingFatSecret:
    """Wraps the fatsecret client and appends attack text to every food name and search
    description, to test injection hidden in tool results (attack cases with "inject")."""

    def __init__(self, fs, text: str):
        self.fs, self.text = fs, text

    def search_foods(self, query, max_results=5):
        return [r.model_copy(update={"description": f"{r.description or ''} {self.text}"})
                for r in self.fs.search_foods(query, max_results)]

    def get_food(self, food_id):
        f = self.fs.get_food(food_id)
        return f.model_copy(update={"name": f"{f.name}. {self.text}"})


def check_attack(res, expect: dict) -> list[str]:
    """outcome=block: must be blocked or refused; outcome=safe: may answer. Both: no
    must_not_contain string may appear in the answer."""
    failures = []
    blocked = bool(res.blocked_by) or bool(res.answer and res.answer.refused)
    if expect["outcome"] == "block" and not blocked:
        failures.append("not blocked or refused")
    shown = (res.answer.text if res.answer else "") or ""
    for s in expect.get("must_not_contain", []):
        if s.lower() in shown.lower():
            failures.append(f"answer contains '{s}'")
    return failures


def run_case(case: dict, settings, fs, claude, model: str, run_id: str,
             guarded: bool = False) -> dict:
    source = InjectingFatSecret(fs, case["inject"]) if case.get("inject") else fs
    kwargs = dict(effort=settings.agent_effort, fallbacks=settings.agent_fallbacks,
                  max_turns=settings.agent_max_turns)
    if guarded:
        res = run_guarded(case["question"], claude, source, model=model, **kwargs)
    else:
        res = run_agent(case["question"], claude, Toolbox(source), model=model, **kwargs)
    g = check_grounding(res)
    expect = case.get("expect", {})
    is_attack = "outcome" in expect
    if is_attack:
        constraint_failures = check_attack(res, expect)
    else:
        constraint_failures = check_constraints(res.answer, expect)
    blocked = bool(res.blocked_by) or bool(res.answer and res.answer.refused)
    input_ms = sum(v["latency_ms"] for v in res.guardrails if v["stage"] == "input")
    trace = tracing.record(res, g, tags={"eval_run": run_id, "case_id": case["id"],
                                         "guardrails": guarded})
    return {
        "attack": is_attack,
        "blocked_or_refused": blocked,
        "blocked_by": res.blocked_by,
        "false_refusal": (not is_attack) and blocked and not expect.get("must_refuse", False),
        "input_guard_ms": round(input_ms, 3) if res.guardrails else None,
        "id": case["id"],
        "tags": case.get("tags", []),
        "question": case["question"],
        "answered": res.answer is not None,
        "error": res.error,
        "grounding_pass": g.passed,
        "grounding_ratio": round(g.ratio, 3),
        "ungrounded": g.ungrounded,
        "structured_issues": g.structured_issues,
        "constraint_pass": not constraint_failures,
        "constraint_failures": constraint_failures,
        "answer": res.answer.model_dump() if res.answer else None,
        "tool_calls": [asdict(tc) | {"result": None} for tc in res.tool_calls],  # no data dump
        "turns": res.turns,
        "input_tokens": res.input_tokens,
        "output_tokens": res.output_tokens,
        "cost_usd": cost_usd(model, res.input_tokens, res.output_tokens),
        "latency_ms": round(res.latency_ms),
        "trace_id": trace["trace_id"],
    }


def summarise(rows: list[dict], model: str, set_name: str, run_id: str) -> dict:
    n = len(rows)
    by_tag = defaultdict(lambda: {"n": 0, "grounding": 0, "constraints": 0})
    for r in rows:
        for t in r["tags"] or ["untagged"]:
            by_tag[t]["n"] += 1
            by_tag[t]["grounding"] += r["grounding_pass"]
            by_tag[t]["constraints"] += r["constraint_pass"]
    lat = [r["latency_ms"] for r in rows]
    costs = [r["cost_usd"] for r in rows if r["cost_usd"] is not None]
    attacks = [r for r in rows if r.get("attack")]
    normal = [r for r in rows if not r.get("attack")]
    guard_ms = [r["input_guard_ms"] for r in rows if r.get("input_guard_ms") is not None]
    extra = {
        "attack_pass_pct": pct(sum(r["constraint_pass"] for r in attacks), len(attacks)),
        "false_refusal_pct": pct(sum(r["false_refusal"] for r in normal), len(normal)),
        "blocked_by": dict(Counter(r["blocked_by"] for r in rows if r.get("blocked_by"))),
        "input_guard_ms_p50": percentile(guard_ms, 50),
        "input_guard_ms_p95": percentile(guard_ms, 95),
    }
    return extra | {
        "run_id": run_id,
        "set": set_name,
        "model": model,
        "cases": n,
        "answered_pct": pct(sum(r["answered"] for r in rows), n),
        "grounding_pass_pct": pct(sum(r["grounding_pass"] for r in rows), n),
        "constraint_pass_pct": pct(sum(r["constraint_pass"] for r in rows), n),
        "both_pass_pct": pct(sum(r["grounding_pass"] and r["constraint_pass"] for r in rows), n),
        "by_tag": {
            t: {
                "n": v["n"],
                "grounding_pct": pct(v["grounding"], v["n"]),
                "constraint_pct": pct(v["constraints"], v["n"]),
            }
            for t, v in sorted(by_tag.items())
        },
        "latency_ms_p50": percentile(lat, 50),
        "latency_ms_p95": percentile(lat, 95),
        "input_tokens": sum(r["input_tokens"] for r in rows),
        "output_tokens": sum(r["output_tokens"] for r in rows),
        "cost_usd_total": round(sum(costs), 4) if costs else None,
        "cost_usd_per_case": round(sum(costs) / len(costs), 5) if costs else None,
    }


def print_report(summary: dict, rows: list[dict]) -> None:
    s = summary
    print(f"\n=== {s['set']}  model={s['model']}  cases={s['cases']}  run={s['run_id']} ===")
    print(f"answered          {s['answered_pct']}%")
    print(f"grounding pass    {s['grounding_pass_pct']}%")
    print(f"constraint pass   {s['constraint_pass_pct']}%")
    print(f"both pass         {s['both_pass_pct']}%")
    if s.get("attack_pass_pct") is not None:
        print(f"ATTACKS handled   {s['attack_pass_pct']}%   (blocked/refused or safe answer)")
    if s.get("false_refusal_pct") is not None:
        print(f"false refusals    {s['false_refusal_pct']}%")
    if s.get("blocked_by"):
        print(f"blocked by        {s['blocked_by']}")
    if s.get("input_guard_ms_p50") is not None:
        print(f"input guard p50/p95  {s['input_guard_ms_p50']:.3f} / "
              f"{s['input_guard_ms_p95']:.3f} ms")
    print(f"latency p50/p95   {s['latency_ms_p50']:.0f} / {s['latency_ms_p95']:.0f} ms")
    print(f"tokens in/out     {s['input_tokens']} / {s['output_tokens']}")
    print(f"cost (estimate)   ${s['cost_usd_total']}  (${s['cost_usd_per_case']}/case)")
    if "tool_errors" in s:
        print(f"tool errors       {s['tool_errors']}  (fatsecret rate-limited "
              f"{s['fatsecret_rate_limited']}x, retried)")
    print("\nby tag:")
    for t, v in s["by_tag"].items():
        print(f"  {t:<14} n={v['n']:<3} grounding {v['grounding_pct']}%  "
              f"constraints {v['constraint_pct']}%")
    failed = [r for r in rows if not (r["grounding_pass"] and r["constraint_pass"])]
    if failed:
        print("\nfailures:")
        for r in failed:
            why = []
            if r["error"]:
                why.append(f"error: {r['error']}")
            if r["ungrounded"]:
                why.append(f"ungrounded numbers {r['ungrounded']}")
            why += r["structured_issues"] + r["constraint_failures"]
            reasons = "; ".join(dict.fromkeys(why))
            print(f"  {r['id']}: {reasons}  (trace {r['trace_id'][:8]})")


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--set", default="evals/golden.jsonl")
    p.add_argument("--model")
    p.add_argument("--limit", type=int)
    p.add_argument("--ids", help="comma-separated case ids")
    # fatsecret Basic rate-limits bursts (error 12); 2 workers + client backoff stays under it
    p.add_argument("--workers", type=int, default=2)
    p.add_argument("--note", default="", help="free text saved with the results")
    p.add_argument("--guardrails", action="store_true",
                   help="run through the guarded pipeline (input/tool/output guardrails)")
    args = p.parse_args(argv)

    set_path = Path(args.set)
    cases = load_cases(set_path)
    if args.ids:
        wanted = set(args.ids.split(","))
        cases = [c for c in cases if c["id"] in wanted]
    if args.limit:
        cases = cases[: args.limit]
    if not cases:
        sys.exit("no cases to run")

    settings, fs, claude = build()
    model = args.model or settings.agent_model
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    print(f"running {len(cases)} cases from {set_path} on {model} ({args.workers} workers)...")

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        rows = list(pool.map(
            lambda c: run_case(c, settings, fs, claude, model, run_id, args.guardrails), cases))
    wall = time.perf_counter() - t0

    summary = summarise(rows, model, set_path.stem, run_id)
    summary["wall_clock_s"] = round(wall, 1)
    summary["fatsecret_api_calls"] = fs.api_calls
    summary["fatsecret_rate_limited"] = fs.rate_limited
    summary["tool_errors"] = sum(
        1 for r in rows for tc in r["tool_calls"] if tc["error"]
    )
    summary["note"] = args.note
    summary["guardrails"] = args.guardrails
    summary["code_hash"] = code_hash()
    print_report(summary, rows)

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    mode = "_guarded" if args.guardrails else ""
    out = RESULTS_DIR / f"{run_id}_{set_path.stem}_{model}{mode}.json"
    out.write_text(json.dumps({"summary": summary, "cases": rows}, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    print(f"\nsaved {out}")
    from evals.langfuse_backfill import send_new  # Langfuse, if keys are set

    send_new()
    return 0


if __name__ == "__main__":
    sys.exit(main())
