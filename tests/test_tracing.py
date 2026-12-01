import json

from nutriguard import tracing
from nutriguard.agent.loop import LLMCall, RunResult, ToolCall


def sample_run():
    big = {"results": [{"name": "x" * 50}] * 100}
    return RunResult(
        question="q",
        tool_calls=[ToolCall("search_foods", {"query": "x"}, big, None, 5.0, start_ms=10.0)],
        llm_calls=[LLMCall(1, 0.0, 9.0, 100, 10, "tool_use", "m")],
        model="m",
    )


def test_file_sink(tmp_path):
    p = tmp_path / "t.jsonl"
    tracing.record(sample_run(), path=p, sink="file")
    t = json.loads(p.read_text(encoding="utf-8"))
    assert [s["type"] for s in t["spans"]] == ["llm", "tool"]  # ordered by start
    assert t["spans"][1]["result"]["results"]  # full result kept in file


def test_stdout_sink_truncates(tmp_path, capsys):
    p = tmp_path / "t.jsonl"
    tracing.record(sample_run(), path=p, sink="stdout")
    assert not p.exists()
    line = json.loads(capsys.readouterr().out)
    tool = line["spans"][1]
    assert line["kind"] == "nutriguard_trace"
    assert tool["result"] is None and tool["result_chars"] > tracing.STDOUT_MAX_RESULT_CHARS


def test_stdout_trace_has_no_fatsecret_nutrients():
    from nutriguard.tracing import _compact
    trace = {"spans": [
        {"type": "tool", "name": "get_food", "result": {
            "food_id": "1", "name": "Apple",
            "servings": [{"description": "1 medium", "kcal": 95.0, "protein_g": 0.5}]}},
        {"type": "tool", "name": "calc_totals", "result": {"totals": {"kcal": 95.0}}},
    ]}
    out = _compact(trace)["spans"]
    assert "kcal" not in str(out[0]["result"]) and out[0]["result"]["name"] == "Apple"
    assert out[1]["result"] == {"totals": {"kcal": 95.0}}
