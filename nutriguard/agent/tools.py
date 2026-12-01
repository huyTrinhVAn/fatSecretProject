"""Tool definitions sent to Claude, and their Python implementations."""

from nutriguard.fatsecret import FatSecretClient, FatSecretError, Food

from .calc import CalcError, Portion, calc_totals, compare_totals

# Optional fields instead of nullable ones, and no `strict` on the calc tools: strict
# schemas count every nullable/union field, and with the answer schema the request went
# over the API limit of 16 (400 "too many parameters with union types"). calc.py validates
# "grams OR serving_id + servings" and returns a clear tool error instead.
_ITEMS_SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "food_id": {"type": "string"},
            "grams": {"type": "number", "description": "omit when using servings"},
            "serving_id": {"type": "string", "description": "a serving_id from get_food"},
            "servings": {"type": "number", "description": "how many of that serving"},
        },
        "required": ["food_id"],
        "additionalProperties": False,
    },
}

TOOL_DEFS = [
    {
        "name": "search_foods",
        "description": (
            "Search the fatsecret food database. Returns up to 5 candidate foods with food_id, "
            "name, brand and a short description. Call get_food on a result before using its "
            "nutrients."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Food name, e.g. 'greek yogurt'"}
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_food",
        "description": (
            "Get full nutrition data for one food: every serving with its gram weight and "
            "nutrients, plus nutrients per 100 g."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"food_id": {"type": "string"}},
            "required": ["food_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "calc_totals",
        "description": (
            "Compute nutrients for portions of foods already fetched with get_food, and their "
            "totals (kcal, protein, carbs, fat, fibre). Use this for every number you report. "
            "Each item is EITHER grams OR a number of one serving (serving_id + servings), "
            "never both. Use servings when the serving has no gram weight, or to mix serving "
            "sizes of one food as separate items."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"items": _ITEMS_SCHEMA},
            "required": ["items"],
            "additionalProperties": False,
        },
    },
    {
        "name": "compare_totals",
        "description": (
            "Compare two sets of portions (before/after a swap, option A vs B). Returns both "
            "totals and the change (after - before) for each nutrient. Use this whenever you "
            "report a difference, saving or increase: never subtract or add numbers yourself."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"before": _ITEMS_SCHEMA, "after": _ITEMS_SCHEMA},
            "required": ["before", "after"],
            "additionalProperties": False,
        },
    },
]


class ToolError(Exception):
    pass


class Toolbox:
    """Runs tools for one request and remembers foods fetched during it.

    With sanitize=True, instruction-like text inside fatsecret data (food names,
    descriptions) is cut before the model sees it; each hit is recorded in `injections`.
    """

    def __init__(self, fatsecret: FatSecretClient, sanitize: bool = False):
        self.fs = fatsecret
        self.foods: dict[str, Food] = {}
        self.sanitize = sanitize
        self.injections: list[str] = []

    def _clean(self, result: dict) -> dict:
        if not self.sanitize:
            return result
        from nutriguard.guardrails.injection import sanitize

        return sanitize(result, self.injections)

    def run(self, name: str, args: dict) -> dict:
        """Returns the tool result. Raises ToolError for errors the model should see."""
        try:
            if name == "search_foods":
                results = self.fs.search_foods(args["query"], max_results=5)
                return self._clean(
                    {"results": [r.model_dump(exclude_none=True) for r in results]}
                )
            if name == "get_food":
                food = self.fs.get_food(args["food_id"])
                self.foods[food.food_id] = food
                return self._clean(food.for_model())
            if name == "calc_totals":
                return self._clean(calc_totals(self._portions(args["items"])))
            if name == "compare_totals":
                return self._clean(compare_totals(
                    self._portions(args["before"]), self._portions(args["after"])
                ))
        except (FatSecretError, CalcError, KeyError, TypeError, ValueError) as e:
            raise ToolError(str(e)) from e
        raise ToolError(f"unknown tool {name}")

    def _portions(self, items: list[dict]) -> list[Portion]:
        out = []
        for it in items:
            food = self.foods.get(str(it["food_id"]))
            if food is None:
                raise ToolError(f"food_id {it['food_id']} was not fetched; call get_food first")
            out.append(
                Portion(
                    food,
                    grams=None if it.get("grams") is None else float(it["grams"]),
                    serving_id=None if it.get("serving_id") is None else str(it["serving_id"]),
                    servings=None if it.get("servings") is None else float(it["servings"]),
                )
            )
        return out
