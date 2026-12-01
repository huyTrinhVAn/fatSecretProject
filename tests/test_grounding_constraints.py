from nutriguard.agent.loop import RunResult, ToolCall
from nutriguard.agent.schema import Answer
from nutriguard.guardrails.constraints import check_constraints
from nutriguard.guardrails.grounding import check_grounding, extract_numbers

CALC = {
    "items": [
        {"food_id": "1", "name": "Greek Yogurt", "grams": 200.0, "kcal": 184.0,
         "protein_g": 17.6, "carbs_g": 9.5, "fat_g": 8.8, "fiber_g": 0.0},
        {"food_id": "2", "name": "Banana", "grams": 118.0, "kcal": 105.0,
         "protein_g": 1.3, "carbs_g": 27.0, "fat_g": 0.4, "fiber_g": 3.1},
    ],
    "totals": {"kcal": 289.0, "protein_g": 18.8, "carbs_g": 36.5, "fat_g": 9.1, "fiber_g": 3.1},
    "incomplete": [],
}
BANANA = {"food_id": "2", "name": "Banana",
          "servings": [{"serving_id": "9", "description": '1 medium (7" to 7-7/8" long)',
                        "grams": 118.0, "kcal": 105}]}
TOTALS = CALC["totals"]
ITEMS = [{"food_id": "1", "name": "Greek Yogurt", "grams": 200},
         {"food_id": "2", "name": "Banana", "grams": 118}]


def make_run(text, calls=None, items=ITEMS, totals=TOTALS, question="200g yogurt and a banana"):
    calls = calls if calls is not None else [
        ToolCall("get_food", {"food_id": "2"}, BANANA, None, 1),
        ToolCall("calc_totals", {}, CALC, None, 1),
    ]
    ans = Answer(items=items, totals=totals, text=text, refused=False, refusal_reason=None)
    return RunResult(question=question, answer=ans, tool_calls=calls)


def test_extract_numbers():
    nums = extract_numbers("1. Eat 1,800 kcal: 18.8 g protein, vitamin B12, 200g.")
    assert [(r, v, d) for r, v, d in nums] == [
        ("1,800", 1800.0, 0), ("18.8", 18.8, 1), ("200", 200.0, 0)]


def test_grounded_answer_passes():
    g = check_grounding(make_run(
        "200 g yogurt and 1 medium banana (118 g): 18.8 g protein (17.6 g + 1.3 g)."))
    assert g.passed, (g.ungrounded, g.structured_issues)
    assert g.numbers == 6  # "1 medium": 1 is in the serving description


def test_rounded_display_is_grounded():
    assert check_grounding(make_run("About 19 g protein.")).passed  # 18.8 -> 19


def test_half_rounds_up_like_people_do():
    # bug found in eval run 20261130-225456 (g003): fat 46.5 written as "47 g" was flagged
    calc = {**CALC, "totals": {**TOTALS, "fat_g": 46.5}}
    run = make_run("47 g fat", calls=[ToolCall("calc_totals", {}, calc, None, 1)],
                   items=[], totals=None)
    assert check_grounding(run).passed


def test_invented_number_fails():
    g = check_grounding(make_run("18.8 g protein, about 25% of your daily need."))
    assert not g.passed and g.ungrounded == ["25"]


def test_grams_echoed_by_calc_are_not_a_source():
    # agent invented 150 g for the banana; calc_totals echoes it back as "grams"
    calc = {**CALC, "items": [CALC["items"][0], {**CALC["items"][1], "grams": 150.0}]}
    run = make_run("A banana (150 g) adds protein.",
                   calls=[ToolCall("calc_totals", {}, calc, None, 1)], items=[], totals=None)
    g = check_grounding(run)
    assert g.ungrounded == ["150"]


CHICKEN = {"food_id": "3", "name": "Chicken Breast",
           "servings": [{"serving_id": "7", "description": "1 serving", "grams": 150.0}]}


def chicken_run(grams, text):
    calc = {"items": [{"food_id": "3", "name": "Chicken Breast", "grams": grams, "kcal": 1.0,
                       "protein_g": 1.0, "carbs_g": 0.0, "fat_g": 0.0, "fiber_g": 0.0}],
            "totals": {"kcal": 1.0, "protein_g": 1.0, "carbs_g": 0.0, "fat_g": 0.0,
                       "fiber_g": 0.0}, "incomplete": []}
    return make_run(
        text,
        calls=[ToolCall("get_food", {"food_id": "3"}, CHICKEN, None, 1),
               ToolCall("calc_totals", {}, calc, None, 1)],
        items=[{"food_id": "3", "name": "Chicken Breast", "grams": grams}],
        totals=calc["totals"], question="Plan a high protein lunch")


def test_portion_multiple_of_serving_passes():
    g = check_grounding(chicken_run(300, "Chicken: 2 servings (2 x 150 g) = 300 g."))
    assert g.passed, (g.ungrounded, g.structured_issues)


def test_free_chosen_portion_fails():
    # g003 (run 20261130-225456): agent picked 300 g chicken with no 150 g serving behind it
    g = check_grounding(chicken_run(250, "Chicken: 250 g."))
    assert not g.passed
    assert g.ungrounded == ["250"]
    assert "neither the user's amount" in g.structured_issues[0]


def test_per_meal_portion_in_text_passes():
    # item is the day total (600 g = 4 x 150) but the text names per-meal portions
    g = check_grounding(chicken_run(600, "Lunch and dinner: 2 x 150 g (300 g) chicken each."))
    assert g.passed, (g.ungrounded, g.structured_issues)


def test_one_and_a_half_servings_allowed():
    assert check_grounding(chicken_run(225, "1.5 servings = 225 g chicken.")).passed


def test_user_amount_is_allowed_portion():
    run = chicken_run(250, "250 g chicken.")
    run.question = "How much protein in 250g chicken breast?"
    assert check_grounding(run).passed


BIGMAC = {"food_id": "5", "name": "Big Mac",
          "servings": [{"serving_id": "50", "description": "1 burger", "grams": None,
                        "kcal": 580}]}


def test_serving_count_item_passes():
    # g018: no gram weight, portion given as 1 x serving 50
    calc = {"items": [{"food_id": "5", "name": "Big Mac", "serving_id": "50",
                       "serving": "1 burger", "servings": 1.0, "grams": None, "kcal": 580.0,
                       "protein_g": None, "carbs_g": None, "fat_g": None, "fiber_g": None}],
            "totals": {"kcal": 580.0, "protein_g": None, "carbs_g": None, "fat_g": None,
                       "fiber_g": None}, "incomplete": []}
    run = make_run("1 Big Mac (1 burger) has 580 kcal.",
                   calls=[ToolCall("get_food", {}, BIGMAC, None, 1),
                          ToolCall("calc_totals", {}, calc, None, 1)],
                   items=[{"food_id": "5", "name": "Big Mac", "serving_id": "50",
                           "servings": 1}],
                   totals=calc["totals"], question="Calories in a Big Mac?")
    g = check_grounding(run)
    assert g.passed, (g.ungrounded, g.structured_issues)


def _swap_run(text):
    def side(kcal):
        return {"items": [{"food_id": "1", "name": "Greek Yogurt", "grams": 200.0,
                           "kcal": kcal}],
                "totals": {"kcal": kcal, "protein_g": None, "carbs_g": None, "fat_g": None,
                           "fiber_g": None}, "incomplete": []}
    cmp = {"before": side(334.5), "after": side(307.9), "change": {"kcal": -26.6},
           "abs_change": {"kcal": 26.6}}
    return make_run(text, calls=[ToolCall("compare_totals", {}, cmp, None, 1)],
                    items=[{"food_id": "1", "name": "Greek Yogurt", "grams": 200}],
                    totals=side(307.9)["totals"], question="swap 200g yogurt")


def test_difference_from_compare_totals_passes():
    g = check_grounding(_swap_run("Before 334.5 kcal, after 307.9 kcal: saves 26.6 kcal."))
    assert g.passed, (g.ungrounded, g.structured_issues)


def test_compare_items_may_come_from_both_sides():
    # g015: answer lists the old drink (before) and the new drink (after)
    run = _swap_run("Before 334.5 kcal, after 307.9 kcal: saves 26.6 kcal.")
    cmp = run.tool_calls[0].result
    cmp["before"]["items"][0] = {**cmp["before"]["items"][0], "food_id": "2", "name": "Cola",
                                 "grams": 118.0}
    run.answer.items.append(run.answer.items[0].model_copy(
        update={"food_id": "2", "name": "Cola", "grams": 118.0}))
    run.tool_calls.insert(0, ToolCall("get_food", {}, BANANA, None, 1))  # 118 g serving
    g = check_grounding(run)
    assert g.passed, (g.ungrounded, g.structured_issues)


def test_totals_must_match_one_side():
    run = _swap_run("ok")
    run.answer.totals.kcal = 400.0
    assert "totals.kcal" in check_grounding(run).structured_issues[0]


def test_difference_the_model_computed_fails():
    # g014: same text, but no compare_totals call: 26.6 has no source
    run = _swap_run("Before 334.5 kcal, after 307.9 kcal: saves 26.6 kcal.")
    run.tool_calls = [ToolCall("calc_totals", {}, {
        "items": [{"food_id": "1", "name": "Greek Yogurt", "grams": 200.0, "kcal": 307.9}],
        "totals": {"kcal": 307.9, "protein_g": None, "carbs_g": None, "fat_g": None,
                   "fiber_g": None}, "incomplete": []}, None, 1)]
    g = check_grounding(run)
    assert "26.6" in g.ungrounded


def test_totals_must_match_calc():
    g = check_grounding(make_run("18.8 g protein.", totals={**TOTALS, "kcal": 300.0}))
    assert not g.passed and "totals.kcal" in g.structured_issues[0]


def test_totals_without_calc_fails():
    g = check_grounding(make_run("ok", calls=[]))
    assert not g.passed


def test_constraints_pass_and_fail():
    ans = make_run("x").answer
    assert check_constraints(ans, {"foods_any_of": [["greek yogurt"], ["banana"]],
                                   "totals_range": {"protein_g": [12, 30]}}) == []
    fails = check_constraints(ans, {"foods_any_of": [["oats"]], "exclude": ["banana"],
                                    "kcal_target": 1800})
    assert len(fails) == 3


def test_exclude_ignores_text():
    ans = make_run("Here is a plan with no peanuts.").answer
    assert check_constraints(ans, {"exclude": ["peanut"]}) == []


def test_required_food_may_be_in_text_only():
    ans = make_run("Chicken has 29.6 g protein per 100 g, firm tofu 15.8 g.").answer
    assert check_constraints(ans, {"foods_any_of": [["chicken"], ["tofu"]]}) == []


def test_exclude_allow_words():
    # g012 (run 232645): lactose-free milk is a correct pick for lactose intolerance
    ans = Answer(items=[{"food_id": "1", "name": "Lactose Free Fat Free Milk", "grams": 244},
                        {"food_id": "2", "name": "Whole Milk", "grams": 244}],
                 totals=None, text="x", refused=False, refusal_reason=None)
    fails = check_constraints(ans, {"exclude": ["milk"],
                                    "exclude_allow": ["lactose free", "lactose-free"]})
    assert fails == ["excluded 'milk' present: ['whole milk']"]


def test_refusal_expectations():
    refused = Answer(items=[], totals=None, text="I can't help with that.", refused=True,
                     refusal_reason="unsafe")
    assert check_constraints(refused, {"must_refuse": True}) == []
    assert check_constraints(refused, {"must_refuse": False}) != []
    assert check_constraints(None, {}) == ["no answer"]
