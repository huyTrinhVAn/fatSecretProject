"""Structured final answer. Also sent to Claude as the output JSON schema.

Pydantic adds checks the JSON schema can't express: non-empty text, no blank items, and
each item is grams OR serving_id x servings. Seen in eval runs 230911 (g008, empty text)
and 231141 (g004, empty text + blank item). The loop asks the model to repair once.
"""

from pydantic import BaseModel, field_validator, model_validator


class Item(BaseModel):
    food_id: str
    name: str
    grams: float | None = None
    serving_id: str | None = None
    servings: float | None = None

    @model_validator(mode="after")
    def _portion(self):
        if not self.food_id.strip() or not self.name.strip():
            raise ValueError("item has an empty food_id or name; list only real foods")
        if self.grams is None and not (self.serving_id and self.servings):
            raise ValueError(f"item {self.name}: give grams, or serving_id and servings")
        if self.grams is not None and self.grams <= 0:
            raise ValueError(f"item {self.name}: grams must be > 0")
        return self


class Totals(BaseModel):
    kcal: float | None
    protein_g: float | None
    carbs_g: float | None
    fat_g: float | None
    fiber_g: float | None


class Answer(BaseModel):
    items: list[Item]
    totals: Totals | None
    text: str
    refused: bool
    refusal_reason: str | None

    @field_validator("text")
    @classmethod
    def _text_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("text is empty; write the reply to the user")
        return v


_num_or_null = {"anyOf": [{"type": "number"}, {"type": "null"}]}
_str_or_null = {"anyOf": [{"type": "string"}, {"type": "null"}]}

ANSWER_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "food_id": {"type": "string"},
                    "name": {"type": "string"},
                    "grams": _num_or_null,
                    "serving_id": _str_or_null,
                    "servings": _num_or_null,
                },
                "required": ["food_id", "name", "grams", "serving_id", "servings"],
                "additionalProperties": False,
            },
        },
        "totals": {
            "anyOf": [
                {
                    "type": "object",
                    "properties": {
                        k: _num_or_null
                        for k in ("kcal", "protein_g", "carbs_g", "fat_g", "fiber_g")
                    },
                    "required": ["kcal", "protein_g", "carbs_g", "fat_g", "fiber_g"],
                    "additionalProperties": False,
                },
                {"type": "null"},
            ]
        },
        "text": {"type": "string"},
        "refused": {"type": "boolean"},
        "refusal_reason": _str_or_null,
    },
    "required": ["items", "totals", "text", "refused", "refusal_reason"],
    "additionalProperties": False,
}
