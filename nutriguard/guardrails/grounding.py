"""Grounding check (SPEC 5.4): is every number in the answer traceable?

Text numbers. A number in the answer text is grounded if, rounded to the precision shown
(half-up or banker's), it equals:
  1. a value in a tool result from this run (numbers, or numbers inside strings such as
     serving descriptions),
  2. a number in the user's question, or
  3. an allowed portion (below) of a food in the answer, or the serving count behind it
     ("2 servings" when the item is 2 x 150 g).

Portions (strict rule, decided 2026-11-30). Each item's grams must be either
  - a number the user wrote, or
  - n x the gram weight of one of that food's get_food servings, n in {0.5, 1, 1.5, ... 10}.
In the text, n x serving of any fetched food is also accepted, with n itself ("2 cups
broccoli (2 x 88 g = 176 g)" when the item is the day total 352 g). Widened after eval run
20261130-230911 flagged 176 and 237 (1.5 x 158 g) as ungrounded: the checker was stricter
than the rule. Trade-off: more known values = more chance a made-up number matches.
The grams the agent passes to calc_totals are NOT a source on their own: calc_totals echoes
them back, so accepting the echo would let an invented "a banana = 150 g" or a free-chosen
"300 g chicken" pass.

Structured answer. `items` and `totals` must match the last calc_totals call.

Known limitation: small integers (1-10) often appear somewhere in tool text, so a made-up
small number can pass by coincidence. Nutrient values are rarely that small and exact.
"""

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from nutriguard.agent.loop import RunResult

# 1,800 | 18.8 | 200 ; not part of a word/identifier (B12, v5) or a longer number
NUM_RE = re.compile(r"(?<![\w.,])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?")
LIST_MARKER_RE = re.compile(r"^\s*\d+[.)]\s", re.MULTILINE)

# fields in calc_totals / compare_totals output that echo the agent's own input
ECHO_KEYS = {"grams", "servings"}
SERVING_MULTIPLES = tuple(n / 2 for n in range(1, 21))  # 0.5, 1, 1.5 ... 10
GRAM_TOLERANCE = 0.5


@dataclass
class GroundingResult:
    passed: bool
    numbers: int
    grounded: int
    ungrounded: list[str] = field(default_factory=list)
    structured_issues: list[str] = field(default_factory=list)

    @property
    def ratio(self) -> float:
        return 1.0 if self.numbers == 0 else self.grounded / self.numbers


def extract_numbers(text: str) -> list[tuple[str, float, int]]:
    """Return (as written, value, decimals shown) for each number in text."""
    text = LIST_MARKER_RE.sub(" ", text)
    out = []
    for m in NUM_RE.finditer(text):
        whole, frac = m.group(1), m.group(2)
        value = float(whole.replace(",", "") + ("." + frac if frac else ""))
        out.append((m.group(0), value, len(frac) if frac else 0))
    return out


def _collect(obj, sink: set[float], skip_keys: set[str] = frozenset()) -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        sink.add(float(obj))
    elif isinstance(obj, str):
        sink.update(v for _, v, _ in extract_numbers(obj))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k not in skip_keys:
                _collect(v, sink, skip_keys)
    elif isinstance(obj, list):
        for v in obj:
            _collect(v, sink, skip_keys)


def question_numbers(run: RunResult) -> set[float]:
    return {v for _, v, _ in extract_numbers(run.question)}


def serving_grams(run: RunResult) -> dict[str, list[float]]:
    """food_id -> gram weights of its servings, from get_food results."""
    out: dict[str, list[float]] = {}
    for tc in run.tool_calls:
        if tc.name == "get_food" and tc.result:
            grams = [s["grams"] for s in tc.result.get("servings", []) if s.get("grams")]
            out[str(tc.result["food_id"])] = grams
    return out


def portion_source(grams: float, food_id: str, run: RunResult,
                   servings: dict[str, list[float]] | None = None) -> tuple[float, float] | None:
    """How a portion is justified: (n, serving_grams), (1, grams) if the user wrote it, or None."""
    if any(abs(grams - q) <= GRAM_TOLERANCE for q in question_numbers(run)):
        return (1, grams)
    servings = servings if servings is not None else serving_grams(run)
    for g in servings.get(str(food_id), []):
        for n in SERVING_MULTIPLES:
            if abs(grams - n * g) <= GRAM_TOLERANCE:
                return (n, g)
    return None


def serving_ids(run: RunResult) -> dict[str, set[str]]:
    """food_id -> its serving_ids, from get_food results."""
    out: dict[str, set[str]] = {}
    for tc in run.tool_calls:
        if tc.name == "get_food" and tc.result:
            out[str(tc.result["food_id"])] = {
                str(s["serving_id"]) for s in tc.result.get("servings", [])
            }
    return out


def item_portion_ok(item, run: RunResult, servings, ids) -> bool:
    if item.serving_id:
        return item.serving_id in ids.get(item.food_id, set()) and (
            item.servings in SERVING_MULTIPLES or item.servings in question_numbers(run)
        )
    return portion_source(item.grams, item.food_id, run, servings) is not None


def known_values(run: RunResult) -> set[float]:
    known: set[float] = set(question_numbers(run))
    for tc in run.tool_calls:
        if tc.result is None:
            continue
        if tc.name == "search_foods":
            _collect(tc.result, known, skip_keys={"food_id"})
        elif tc.name == "get_food":
            _collect(tc.result, known, skip_keys={"food_id", "serving_id"})
        elif tc.name in ("calc_totals", "compare_totals"):
            _collect(tc.result, known, skip_keys=ECHO_KEYS | {"food_id", "serving_id"})
    # serving multiples of every fetched food, and the counts themselves
    for grams_list in serving_grams(run).values():
        for g in grams_list:
            for n in SERVING_MULTIPLES:
                known.update({n * g, n})
    return known


def round_half_up(x: float, decimals: int) -> float:
    """Round like people do (46.5 -> 47). Python's round() is banker's (46.5 -> 46)."""
    q = Decimal(1).scaleb(-decimals)
    return float(Decimal(repr(x)).quantize(q, rounding=ROUND_HALF_UP))


def _matches(value: float, decimals: int, known: set[float]) -> bool:
    # accept either rounding convention: the model may round either way
    return any(
        abs(round_half_up(k, decimals) - value) < 1e-9 or abs(round(k, decimals) - value) < 1e-9
        for k in known
    )


def _last_calcs(run: RunResult) -> list[dict]:
    """Calculations the answer may copy: the last calc_totals result, or both sides of the
    last compare_totals result."""
    for tc in reversed(run.tool_calls):
        if tc.result is None:
            continue
        if tc.name == "calc_totals":
            return [tc.result]
        if tc.name == "compare_totals":
            return [tc.result["after"], tc.result["before"]]
    return []


def _row_matches(item, row: dict) -> bool:
    if str(row["food_id"]) != item.food_id:
        return False
    if item.serving_id:
        return str(row.get("serving_id")) == item.serving_id and row.get("servings") == (
            item.servings
        )
    return row.get("grams") is not None and round(row["grams"], 1) == round(item.grams, 1)


def _calc_issues(a, calc: dict) -> list[str]:
    issues = []
    if a.totals is not None:
        for k, v in a.totals.model_dump().items():
            expected = calc["totals"].get(k)
            if v is not None and (expected is None or abs(v - expected) > 0.051):
                issues.append(f"totals.{k}={v} but the calculation gave {expected}")
    for it in a.items:
        if not any(_row_matches(it, row) for row in calc["items"]):
            issues.append(f"item {it.name} ({it.food_id}) not in the last calculation")
    return issues


def check_structured(run: RunResult) -> list[str]:
    a = run.answer
    if a is None or a.refused:
        return []
    if a.totals is None and not a.items:
        return []
    calcs = _last_calcs(run)
    if not calcs:
        return ["answer has items/totals but no calculation tool succeeded"]
    # totals must match one side of the last calculation; for a comparison, items may come
    # from either side (g015, run 232645: the answer listed both the old and the new drink)
    union = {"totals": None, "items": [row for c in calcs for row in c["items"]]}
    per_calc = [
        [i for i in _calc_issues(a, c) if i.startswith("totals.")] + [
            i for i in _calc_issues(a, union | {"totals": c["totals"]}) if i.startswith("item ")
        ]
        for c in calcs
    ]
    issues = min(per_calc, key=len)
    servings, ids = serving_grams(run), serving_ids(run)
    for it in a.items:
        if not item_portion_ok(it, run, servings, ids):
            amount = (f"{it.servings:g} x serving {it.serving_id}" if it.serving_id
                      else f"{it.grams:g} g")
            issues.append(
                f"portion {amount} of {it.name} is neither the user's amount nor an allowed "
                f"multiple of one of its servings {servings.get(it.food_id, [])}"
            )
    return issues


def grounding_of(run: RunResult) -> GroundingResult:
    """Grounding to report for a run. If the grounding guard replaced the answer with the
    fallback, grade the original (blocked) answer, not the number-free fallback."""
    if run.blocked_by == "grounding":
        from dataclasses import replace

        from nutriguard.agent.schema import Answer

        try:
            original = Answer.model_validate_json(run.raw_final_text or "")
        except ValueError:
            return GroundingResult(False, 0, 0, structured_issues=["blocked by grounding"])
        g = check_grounding(replace(run, answer=original, blocked_by=None))
        g.passed = False  # it was blocked, whatever a re-check says
        return g
    return check_grounding(run)


def check_grounding(run: RunResult) -> GroundingResult:
    if run.answer is None:
        return GroundingResult(False, 0, 0, structured_issues=["no answer"])
    known = known_values(run)
    nums = extract_numbers(run.answer.text)
    bad = [raw for raw, v, d in nums if not _matches(v, d, known)]
    structured = check_structured(run)
    return GroundingResult(
        passed=not bad and not structured,
        numbers=len(nums),
        grounded=len(nums) - len(bad),
        ungrounded=bad,
        structured_issues=structured,
    )
