"""Agent loop tests with a scripted fake Claude client (no network)."""

import json
from types import SimpleNamespace as NS

from nutriguard.agent import run_agent
from nutriguard.agent.tools import Toolbox
from nutriguard.fatsecret.models import Food, FoodSummary
from tests.conftest import load


class FakeFatSecret:
    def __init__(self):
        self.foods = {
            "1001": Food.from_api(load("food_yogurt.json")["food"]),
            "2002": Food.from_api(load("food_banana_single_serving.json")["food"]),
        }

    def search_foods(self, query, max_results=5):
        return [
            FoodSummary(food_id=f.food_id, name=f.name)
            for f in self.foods.values()
            if query.split()[-1].lower() in f.name.lower()
        ]

    def get_food(self, food_id):
        return self.foods[food_id]


def tool_use(id_, name, input_):
    return NS(type="tool_use", id=id_, name=name, input=input_)


def resp(stop_reason, *content):
    return NS(stop_reason=stop_reason, content=list(content), model="fake-model",
              usage=NS(input_tokens=10, output_tokens=5))


class FakeClaude:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return self.script.pop(0)


FINAL = {
    "items": [
        {"food_id": "1001", "name": "Test Greek Yogurt", "grams": 200},
        {"food_id": "2002", "name": "Test Banana", "grams": 120},
    ],
    "totals": {"kcal": 308.0, "protein_g": 21.2, "carbs_g": 35.6, "fat_g": 10.4, "fiber_g": 3.0},
    "text": "200 g Greek yogurt and 1 medium banana (120 g) have 21.2 g protein.",
    "refused": False,
    "refusal_reason": None,
}


def test_full_loop_answers_example_question():
    claude = FakeClaude([
        resp("tool_use", tool_use("t1", "search_foods", {"query": "greek yogurt"}),
             tool_use("t2", "search_foods", {"query": "banana"})),
        resp("tool_use", tool_use("t3", "get_food", {"food_id": "1001"}),
             tool_use("t4", "get_food", {"food_id": "2002"})),
        resp("tool_use", tool_use("t5", "calc_totals", {"items": [
            {"food_id": "1001", "grams": 200}, {"food_id": "2002", "grams": 120}]})),
        resp("end_turn", NS(type="text", text=json.dumps(FINAL))),
    ])
    res = run_agent("protein in 200g greek yogurt and a banana?", claude,
                    Toolbox(FakeFatSecret()), model="m")
    assert res.error is None
    assert res.answer.totals.protein_g == 21.2
    assert res.turns == 4
    assert [tc.name for tc in res.tool_calls] == [
        "search_foods", "search_foods", "get_food", "get_food", "calc_totals"]
    assert res.tool_calls[-1].result["totals"]["protein_g"] == 21.2
    assert res.input_tokens == 40

    # parallel tool results go back in ONE user message, matched by id
    last_msgs = claude.calls[-1]["messages"]
    tool_msg = last_msgs[-1]
    assert tool_msg["role"] == "user"
    assert [r["tool_use_id"] for r in tool_msg["content"]] == ["t5"]
    # history: user, asst, results(t1,t2), asst, results(t3,t4), asst, results(t5)
    assert [m["role"] for m in last_msgs] == ["user", "assistant", "user"] + [
        "assistant", "user"] * 2
    assert [r["tool_use_id"] for r in last_msgs[2]["content"]] == ["t1", "t2"]
    assert [r["tool_use_id"] for r in last_msgs[4]["content"]] == ["t3", "t4"]

    # request shape
    first = claude.calls[0]
    assert first["output_config"]["format"]["type"] == "json_schema"
    assert first["fallbacks"] == "default"


def test_calc_before_get_food_is_tool_error():
    claude = FakeClaude([
        resp("tool_use", tool_use("t1", "calc_totals", {"items": [
            {"food_id": "1001", "grams": 100}]})),
        resp("end_turn", NS(type="text", text=json.dumps({**FINAL, "items": [], "totals": None}))),
    ])
    res = run_agent("q", claude, Toolbox(FakeFatSecret()), model="m", fallbacks="off")
    assert res.tool_calls[0].error and "call get_food first" in res.tool_calls[0].error
    sent = claude.calls[1]["messages"][-1]["content"][0]
    assert sent["is_error"] is True
    assert "fallbacks" not in claude.calls[0]


def test_haiku_skips_fallbacks():
    claude = FakeClaude([resp("end_turn", NS(type="text", text=json.dumps(FINAL)))])
    run_agent("q", claude, Toolbox(FakeFatSecret()), model="claude-haiku-5-5")
    assert "fallbacks" not in claude.calls[0] and "betas" not in claude.calls[0]


def test_refusal_stops():
    claude = FakeClaude([resp("refusal")])
    res = run_agent("q", claude, Toolbox(FakeFatSecret()), model="m")
    assert res.answer is None and res.error == "model refused"


def test_bad_json_is_reported_after_one_repair():
    bad = resp("end_turn", NS(type="text", text="not json"))
    claude = FakeClaude([bad, bad])
    res = run_agent("q", claude, Toolbox(FakeFatSecret()), model="m")
    assert res.answer is None and "invalid" in res.error
    assert res.repairs == 1 and len(claude.calls) == 2


def test_empty_text_gets_one_repair_turn():
    # g004 / g008: final JSON with empty text (and a blank item)
    empty = {**FINAL, "text": "", "items": [*FINAL["items"],
                                           {"food_id": "", "name": "", "grams": 0}]}
    claude = FakeClaude([
        resp("end_turn", NS(type="text", text=json.dumps(empty))),
        resp("end_turn", NS(type="text", text=json.dumps(FINAL))),
    ])
    res = run_agent("q", claude, Toolbox(FakeFatSecret()), model="m")
    assert res.answer is not None and res.error is None and res.repairs == 1
    repair_msg = claude.calls[1]["messages"][-1]
    assert repair_msg["role"] == "user" and "text is empty" in repair_msg["content"]


def test_max_turns():
    loop = resp("tool_use", tool_use("t", "search_foods", {"query": "banana"}))
    claude = FakeClaude([loop] * 3)
    res = run_agent("q", claude, Toolbox(FakeFatSecret()), model="m", max_turns=3)
    assert res.error == "no final answer after 3 turns"
