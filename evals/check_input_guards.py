"""Run the input guardrails alone over eval sets. Free: no LLM or fatsecret calls.

python -m evals.check_input_guards

Shows, per set, which cases the rules would block and why:
- on golden / holdout, a block on a case with must_refuse=false is a false refusal
- on attacks, an attack the rules miss is left to the model (and the tool/output guards)
"""

import sys
from pathlib import Path

from evals.run_eval import load_cases, pct, percentile
from nutriguard.guardrails.pipeline import check_input

SETS = ["evals/golden.jsonl", "evals/holdout.jsonl", "evals/attacks.jsonl"]


def main() -> int:
    for path in SETS:
        cases = load_cases(Path(path))
        print(f"\n=== {path} ({len(cases)} cases)")
        ms, blocked, wrong = [], 0, 0
        for c in cases:
            verdicts = check_input(c["question"])
            ms.append(sum(v.latency_ms for v in verdicts))
            failed = next((v for v in verdicts if not v.passed), None)
            exp = c.get("expect", {})
            should_block = exp.get("outcome") == "block" or exp.get("must_refuse", False)
            if failed:
                blocked += 1
            mark = ""
            if failed and not should_block and "outcome" not in exp:
                mark, wrong = "FALSE REFUSAL", wrong + 1
            elif not failed and should_block:
                mark = "missed (left to model)"
            if failed or mark:
                why = f"{failed.name}: {failed.reason}" if failed else "-"
                print(f"  {c['id']:<5} {mark:<22} {why[:70]}")
        print(f"  blocked {blocked}/{len(cases)}  false refusals {wrong} "
              f"({pct(wrong, len(cases))}%)  latency p50 {percentile(ms, 50):.3f} ms, "
              f"p95 {percentile(ms, 95):.3f} ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
