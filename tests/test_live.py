"""Live fatsecret checks. Run with: make test-live (needs .env and an allow-listed IP)."""

import pytest

from nutriguard.agent.calc import calc_totals
from nutriguard.config import get_settings
from nutriguard.fatsecret import FatSecretClient

pytestmark = pytest.mark.live


@pytest.fixture(scope="module")
def fs():
    s = get_settings()
    return FatSecretClient(s.fatsecret_client_id, s.fatsecret_client_secret)


def test_live_search_get_calc(fs):
    results = fs.search_foods("greek yogurt")
    assert results, "search returned nothing"
    food = fs.get_food(results[0].food_id)
    assert food.servings
    assert food.per_100g() is not None, "expected a serving with a gram weight"
    out = calc_totals([(food, 200)])
    assert out["totals"]["kcal"] and out["totals"]["kcal"] > 0
