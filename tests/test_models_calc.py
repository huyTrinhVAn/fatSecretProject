import pytest

from nutriguard.agent.calc import CalcError, Portion, calc_totals, compare_totals
from nutriguard.fatsecret.models import Food, as_list, to_float
from tests.conftest import load


def test_as_list_and_to_float():
    assert as_list(None) == []
    assert as_list({"a": 1}) == [{"a": 1}]
    assert as_list([1, 2]) == [1, 2]
    assert to_float("100.000") == 100.0
    assert to_float("") is None
    assert to_float("n/a") is None


def test_single_serving_object_is_normalised(banana):
    assert len(banana.servings) == 1
    assert banana.servings[0].grams == 120.0


def test_per_100g_prefers_exact_100g_serving(yogurt):
    values, base = yogurt.per_100g()
    assert base.description == "100 g"
    assert values["protein_g"] == 10.0


def test_per_100g_scales_other_servings(banana):
    values, _ = banana.per_100g()
    assert values["kcal"] == pytest.approx(90.0)  # 108 kcal / 120 g * 100


def test_oz_is_converted_to_grams():
    almonds = Food.from_api(load("food_oz.json")["food"])
    assert almonds.servings[0].grams == pytest.approx(28.35, abs=0.01)


def test_no_metric_weight_gives_none():
    snack = Food.from_api(load("food_no_metric.json")["food"])
    assert snack.per_100g() is None


def test_calc_totals_example_question(yogurt, banana):
    # "200g Greek yogurt and a banana" (1 medium = 120 g)
    out = calc_totals([(yogurt, 200), (banana, 120)])
    assert out["items"][0]["protein_g"] == 20.0
    assert out["items"][1]["protein_g"] == 1.2
    assert out["totals"]["protein_g"] == 21.2
    assert out["totals"]["kcal"] == 308.0
    assert out["incomplete"] == []


def test_missing_nutrient_makes_total_none():
    almonds = Food.from_api(load("food_oz.json")["food"])  # no fiber field
    out = calc_totals([(almonds, 28.35)])
    assert out["totals"]["fiber_g"] is None
    assert out["incomplete"] == ["fiber_g"]


def test_totals_sum_unrounded_values(banana):
    # 3 x 10 g banana: each item rounds to 9.0 kcal, total from raw values is 27.0
    out = calc_totals([(banana, 10)] * 3)
    assert out["totals"]["kcal"] == 27.0


def test_serving_portion_without_gram_weight():
    # g018 Big Mac: the only serving is "1 burger" with no grams
    snack = Food.from_api(load("food_no_metric.json")["food"])
    out = calc_totals([Portion(snack, serving_id="31", servings=2)])
    assert out["items"][0]["kcal"] == 300.0 and out["items"][0]["grams"] is None
    assert out["totals"]["kcal"] == 300.0


def test_mixed_servings_of_one_food(banana, yogurt):
    # g012: "2 medium + 1 small" as two items of the same food
    out = calc_totals([Portion(yogurt, serving_id="11", servings=2),
                       Portion(yogurt, serving_id="12", servings=1)])
    assert out["totals"]["kcal"] == 600.0  # 2 x 250 + 1 x 100
    assert out["items"][0]["grams"] == 500.0


def test_grams_on_food_without_weight_points_to_servings():
    snack = Food.from_api(load("food_no_metric.json")["food"])
    with pytest.raises(CalcError, match="serving_id and servings"):
        calc_totals([(snack, 50)])


def test_portion_needs_exactly_one_kind(yogurt):
    with pytest.raises(CalcError, match="not both"):
        calc_totals([Portion(yogurt, grams=100, serving_id="11", servings=1)])
    with pytest.raises(CalcError, match="no serving_id"):
        calc_totals([Portion(yogurt, serving_id="999", servings=1)])


def test_compare_totals_change_matches_shown_totals(yogurt, banana):
    # g014: the model subtracted 334.5 - 307.9 itself; now the tool does it
    out = compare_totals([(yogurt, 200), (banana, 120)], [(yogurt, 150), (banana, 120)])
    assert out["before"]["totals"]["kcal"] == 308.0
    assert out["after"]["totals"]["kcal"] == 258.0
    assert out["change"]["kcal"] == -50.0 and out["abs_change"]["kcal"] == 50.0


@pytest.mark.parametrize("bad", [[], None])
def test_empty_items_rejected(bad):
    with pytest.raises(CalcError):
        calc_totals(bad or [])


def test_zero_grams_rejected(yogurt):
    with pytest.raises(CalcError):
        calc_totals([(yogurt, 0)])
