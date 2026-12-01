import json
from pathlib import Path

import pytest

from nutriguard.fatsecret.models import Food

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture
def fixture():
    return load


@pytest.fixture
def yogurt() -> Food:
    return Food.from_api(load("food_yogurt.json")["food"])


@pytest.fixture
def banana() -> Food:
    return Food.from_api(load("food_banana_single_serving.json")["food"])
