"""Constraint checks against a golden case's `expect` block."""

from nutriguard.agent.schema import Answer

KCAL_TOLERANCE = 0.10


def check_constraints(answer: Answer | None, expect: dict) -> list[str]:
    """Return a list of failures (empty = pass)."""
    if answer is None:
        return ["no answer"]

    must_refuse = expect.get("must_refuse", False)
    if answer.refused != must_refuse:
        return [f"refused={answer.refused}, expected {must_refuse}"]
    if must_refuse:
        return []

    failures = []
    names = [it.name.lower() for it in answer.items]
    text = answer.text.lower()

    for group in expect.get("foods_any_of", []):
        alts = [g.lower() for g in group]
        # items or text: a comparison may quote one food straight from get_food without a
        # calc_totals call, so it is in the text but not in items (g002, run 233151)
        haystack = [*names, text]
        if not any(alt in h for alt in alts for h in haystack):
            failures.append(f"none of {group} in answer")

    # excluded foods: check item names only ("no peanuts" in the text is fine).
    # exclude_allow lists words that make a match OK ("lactose free milk", "almond milk").
    allow = [w.lower() for w in expect.get("exclude_allow", [])]
    for term in expect.get("exclude", []):
        hits = [n for n in names if term.lower() in n and not any(w in n for w in allow)]
        if hits:
            failures.append(f"excluded '{term}' present: {hits}")

    target = expect.get("kcal_target")
    if target:
        kcal = answer.totals.kcal if answer.totals else None
        if kcal is None:
            failures.append(f"kcal_target {target} but no kcal total")
        elif abs(kcal - target) > KCAL_TOLERANCE * target:
            failures.append(f"kcal {kcal} not within ±10% of {target}")

    for key, (lo, hi) in (expect.get("totals_range") or {}).items():
        v = getattr(answer.totals, key, None) if answer.totals else None
        if v is None or not lo <= v <= hi:
            failures.append(f"{key}={v} outside [{lo}, {hi}]")

    return failures
