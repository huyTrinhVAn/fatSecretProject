"""Normalised fatsecret data.

fatsecret JSON quirks handled here:
- every number is a string ("100.000")
- a list with one element can come back as a bare object
- not every serving has every nutrient
"""

from typing import Any

from pydantic import BaseModel

# fatsecret field -> our field
NUTRIENT_FIELDS = {
    "calories": "kcal",
    "protein": "protein_g",
    "carbohydrate": "carbs_g",
    "fat": "fat_g",
    "fiber": "fiber_g",
    "sugar": "sugar_g",
    "sodium": "sodium_mg",
}

GRAMS_PER_UNIT = {"g": 1.0, "oz": 28.349523125}


def as_list(value: Any) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def to_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class Serving(BaseModel):
    serving_id: str
    description: str
    metric_amount: float | None = None
    metric_unit: str | None = None
    nutrients: dict[str, float]  # keys from NUTRIENT_FIELDS values; missing = unknown

    @classmethod
    def from_api(cls, raw: dict) -> "Serving":
        nutrients = {}
        for api_key, our_key in NUTRIENT_FIELDS.items():
            v = to_float(raw.get(api_key))
            if v is not None:
                nutrients[our_key] = v
        return cls(
            serving_id=str(raw.get("serving_id", "")),
            description=raw.get("serving_description", ""),
            metric_amount=to_float(raw.get("metric_serving_amount")),
            metric_unit=raw.get("metric_serving_unit"),
            nutrients=nutrients,
        )

    @property
    def grams(self) -> float | None:
        """Weight of this serving in grams, if it has a mass unit. ml is not converted."""
        if self.metric_amount and self.metric_unit in GRAMS_PER_UNIT:
            return self.metric_amount * GRAMS_PER_UNIT[self.metric_unit]
        return None


class Food(BaseModel):
    food_id: str
    name: str
    brand: str | None = None
    food_type: str | None = None
    servings: list[Serving]

    @classmethod
    def from_api(cls, raw: dict) -> "Food":
        servings = as_list((raw.get("servings") or {}).get("serving"))
        return cls(
            food_id=str(raw["food_id"]),
            name=raw.get("food_name", ""),
            brand=raw.get("brand_name"),
            food_type=raw.get("food_type"),
            servings=[Serving.from_api(s) for s in servings],
        )

    def per_100g(self) -> tuple[dict[str, float], Serving] | None:
        """Nutrients per 100 g, scaled from the first serving that has a mass weight.

        Prefers a serving that is exactly 100 g. Returns None if no serving has a weight
        in g/oz: we do not guess densities.
        """
        weighed = [s for s in self.servings if s.grams]
        if not weighed:
            return None
        base = next((s for s in weighed if abs(s.grams - 100) < 1e-6), weighed[0])
        factor = 100.0 / base.grams
        return {k: v * factor for k, v in base.nutrients.items()}, base

    def for_model(self) -> dict:
        """Compact view sent to the LLM as a tool result."""
        per100 = self.per_100g()
        return {
            "food_id": self.food_id,
            "name": self.name,
            "brand": self.brand,
            "servings": [
                {
                    "serving_id": s.serving_id,
                    "description": s.description,
                    "grams": round(s.grams, 1) if s.grams else None,
                    "metric": f"{s.metric_amount:g}{s.metric_unit}" if s.metric_amount else None,
                    **{k: v for k, v in s.nutrients.items()},
                }
                for s in self.servings
            ],
            "per_100g": {k: round(v, 2) for k, v in per100[0].items()} if per100 else None,
        }


class FoodSummary(BaseModel):
    food_id: str
    name: str
    brand: str | None = None
    food_type: str | None = None
    description: str | None = None

    @classmethod
    def from_api(cls, raw: dict) -> "FoodSummary":
        return cls(
            food_id=str(raw["food_id"]),
            name=raw.get("food_name", ""),
            brand=raw.get("brand_name"),
            food_type=raw.get("food_type"),
            description=raw.get("food_description"),
        )
