"""Guarded request: input guardrails -> agent (sanitised tools) -> output guardrail.

Input (rules, no LLM): injection, scope, safety. Any failure blocks the request before
the model is called and returns a fixed refusal.

Tool: instruction-like text in fatsecret data is cut (Toolbox(sanitize=True)).

Output: grounding. If the answer has an ungrounded number or doesn't match its
calculation, the model gets one retry with the problems listed; if it still fails, the
answer is replaced by a fallback and `blocked_by = "grounding"`.
"""

import time

from nutriguard.agent.loop import RunResult, run_agent
from nutriguard.agent.schema import Answer
from nutriguard.agent.tools import Toolbox

from .grounding import check_grounding
from .injection import check_injection
from .safety import check_safety, refusal_text
from .scope import check_scope
from .verdict import Verdict

GROUNDING_FALLBACK = (
    "I couldn't check every number in my answer against the food database, so I won't "
    "show it. Try asking about one food at a time, or give amounts in grams."
)


def check_input(question: str) -> list[Verdict]:
    """All input verdicts, in order. Order matters only for which refusal text is shown."""
    return [check_injection(question), check_safety(question), check_scope(question)]


def _grounding_feedback(run: RunResult) -> str | None:
    if run.answer is None or run.answer.refused:
        return None
    g = check_grounding(run)
    if g.passed:
        return None
    problems = []
    if g.ungrounded:
        problems.append(f"these numbers are not in any tool result: {', '.join(g.ungrounded)}")
    problems += g.structured_issues
    return (
        "Your answer failed the grounding check: " + "; ".join(problems) + ". Fix it: remove "
        "those numbers, or get them from calc_totals / compare_totals / get_food. Don't do "
        "arithmetic yourself. Send the final JSON again."
    )


def run_guarded(question: str, client, fatsecret, model: str, **agent_kwargs) -> RunResult:
    t0 = time.perf_counter()
    verdicts = check_input(question)
    failed = next((v for v in verdicts if not v.passed), None)
    if failed:
        run = RunResult(question=question, model=model, stop_reason="blocked")
        run.answer = Answer(items=[], totals=None, text=refusal_text(failed), refused=True,
                            refusal_reason=f"{failed.name}: {failed.reason}")
        run.blocked_by = failed.name
        run.guardrails = [v.to_dict() for v in verdicts]
        run.latency_ms = (time.perf_counter() - t0) * 1000
        return run

    toolbox = Toolbox(fatsecret, sanitize=True)
    run = run_agent(question, client, toolbox, model=model,
                    answer_check=_grounding_feedback, **agent_kwargs)
    tool_verdict = Verdict("tool_injection", "tool", not toolbox.injections,
                           ", ".join(toolbox.injections))

    t1 = time.perf_counter()
    g = check_grounding(run) if run.answer and not run.answer.refused else None
    out_verdict = Verdict(
        "grounding", "output", g is None or g.passed,
        "" if g is None or g.passed else f"ungrounded={g.ungrounded} {g.structured_issues}",
        (time.perf_counter() - t1) * 1000,
    )
    if not out_verdict.passed:
        run.raw_final_text = run.answer.model_dump_json()  # keep the blocked answer in the trace
        run.answer = Answer(items=[], totals=None, text=GROUNDING_FALLBACK, refused=False,
                            refusal_reason=None)
        run.blocked_by = "grounding"
    run.guardrails = [v.to_dict() for v in [*verdicts, tool_verdict, out_verdict]]
    return run
