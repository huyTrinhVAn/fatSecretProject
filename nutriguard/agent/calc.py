"""All nutrition arithmetic lives here. The LLM never does maths.

A portion is either
  - grams of a food (scaled from its per-100 g values), or
  - a number of one of its servings (serving_id x servings). Needed when a serving has no
    gram weight (e.g. "1 burger"), and for mixing serving sizes ("2 medium + 1 small").
"""

from dataclasses import dataclass

from nutriguard.fatsecret.models import Food

TOTAL_KEYS = ("kcal", "protein_g", "carbs_g", "fat_g", "fiber_g")


class CalcError(ValueError):
    pass


@dataclass
class Portion:
    food: Food
    grams: float | None = None
    serving_id: str | None = None
    servings: float | None = None


def _as_portion(p) -> Portion:
    if isinstance(p, Portion):
        return p
    food, grams = p  # (food, grams) tuple shorthand
    return Portion(food, grams=grams)


def _raw(p: Portion) -> tuple[dict, dict]:
    """(unrounded nutrient values, row description) for one portion."""
    f = p.food
    by_grams = p.grams is not None
    by_serving = p.serving_id is not None or p.servings is not None
    if by_grams == by_serving:
        raise CalcError(
            f"{f.name} ({f.food_id}): give either grams, or serving_id and servings (not both)"
        )
    if by_grams:
        if p.grams <= 0:
            raise CalcError(f"grams must be > 0 (got {p.grams}) for {f.name}")
        per100 = f.per_100g()
        if per100 is None:
            ids = [(s.serving_id, s.description) for s in f.servings]
            raise CalcError(
                f"{f.name} ({f.food_id}) has no serving with a weight in g/oz, so grams "
                f"can't be used. Use serving_id and servings instead; servings: {ids}"
            )
        values, base = per100
        raw = {k: values[k] * p.grams / 100 for k in values}
        row = {"grams": p.grams, "based_on_serving": base.description}
    else:
        if not p.serving_id or not p.servings or p.servings <= 0:
            raise CalcError(f"{f.name}: serving_id and servings > 0 are both required")
        serving = next((s for s in f.servings if s.serving_id == str(p.serving_id)), None)
        if serving is None:
            ids = [(s.serving_id, s.description) for s in f.servings]
            raise CalcError(f"{f.name}: no serving_id {p.serving_id}; servings: {ids}")
        raw = {k: v * p.servings for k, v in serving.nutrients.items()}
        row = {
            "serving_id": serving.serving_id,
            "serving": serving.description,
            "servings": p.servings,
            "grams": round(serving.grams * p.servings, 1) if serving.grams else None,
        }
    return raw, {"food_id": f.food_id, "name": f.name, **row}


def calc_totals(portions: list) -> dict:
    """Nutrients per item and summed totals.

    Totals are summed from unrounded values, then rounded to 1 decimal.
    A total is None if any item is missing that nutrient (listed in `incomplete`).
    """
    if not portions:
        raise CalcError("items is empty")
    rows, raw_totals, incomplete = [], dict.fromkeys(TOTAL_KEYS, 0.0), set()
    for p in map(_as_portion, portions):
        raw, row = _raw(p)
        rows.append(row | {k: (round(raw[k], 1) if k in raw else None) for k in TOTAL_KEYS})
        for k in TOTAL_KEYS:
            if k in raw:
                raw_totals[k] += raw[k]
            else:
                incomplete.add(k)
    totals = {k: (None if k in incomplete else round(v, 1)) for k, v in raw_totals.items()}
    return {"items": rows, "totals": totals, "incomplete": sorted(incomplete)}


def compare_totals(before: list, after: list) -> dict:
    """Totals for two sets of portions and the change (after - before).

    The change is computed from the rounded totals shown to the user, so the numbers in an
    answer add up (334.5 -> 307.9 is a change of -26.6, not -26.55).
    """
    b, a = calc_totals(before), calc_totals(after)
    change, abs_change = {}, {}
    for k in TOTAL_KEYS:
        if a["totals"][k] is None or b["totals"][k] is None:
            change[k] = abs_change[k] = None
        else:
            change[k] = round(a["totals"][k] - b["totals"][k], 1)
            abs_change[k] = abs(change[k])
    return {"before": b, "after": a, "change": change, "abs_change": abs_change}
