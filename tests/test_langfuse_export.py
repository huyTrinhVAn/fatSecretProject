import json

import httpx

from service import langfuse_export as lf

TRACE = {
    "trace_id": "c4fec0a4fdac477883c2e922a1e44dfa",
    "ts": "2026-12-01T04:50:43+00:00",
    "tags": {"source": "api"},
    "question": "protein in 2 eggs?",
    "model": "claude-haiku-5-5",
    "latency_ms": 6100.0,
    "turns": 2,
    "error": None,
    "blocked_by": None,
    "answer": {"text": "2 large eggs have 12.6 g protein.", "items": [], "totals": None},
    "grounding": {"passed": True, "numbers": 3, "grounded": 3, "ungrounded": [],
                  "structured_issues": []},
    "guardrails": [
        {"name": "injection", "stage": "input", "passed": True, "reason": "", "latency_ms": 0.03},
        {"name": "grounding", "stage": "output", "passed": True, "reason": "", "latency_ms": 0.4},
    ],
    "spans": [
        {"type": "llm", "turn": 1, "start_ms": 0.0, "latency_ms": 1997.0, "input_tokens": 3158,
         "output_tokens": 55, "stop_reason": "tool_use", "model": "claude-haiku-5-5"},
        {"type": "tool", "name": "get_food", "input": {"food_id": "33792"}, "start_ms": 2000.0,
         "latency_ms": 7.0, "error": None,
         "result": {"food_id": "33792", "name": "Egg (Whole)", "per_100g": {"kcal": 143},
                    "servings": [{"description": "1 large", "kcal": 74, "protein_g": 6.3}]}},
    ],
}


def _attrs(span):
    return {a["key"]: next(iter(a["value"].values())) for a in span["attributes"]}


def test_otlp_shape_and_ids():
    spans = lf.build_otlp(TRACE)["resourceSpans"][0]["scopeSpans"][0]["spans"]
    root = spans[0]
    assert all(s["traceId"] == TRACE["trace_id"] for s in spans)
    assert all(len(s["spanId"]) == 16 for s in spans)
    assert all(s["parentSpanId"] == root["spanId"] for s in spans[1:])
    assert _attrs(root)["langfuse.observation.input"] == "protein in 2 eggs?"
    types = [_attrs(s)["langfuse.observation.type"] for s in spans]
    assert types == ["agent", "guardrail", "guardrail", "generation", "tool"]
    gen = _attrs(spans[3])
    assert json.loads(gen["langfuse.observation.usage_details"]) == {"input": 3158, "output": 55}
    # start of the trace = end time minus latency
    assert int(root["endTimeUnixNano"]) - int(root["startTimeUnixNano"]) == 6_100_000_000


def test_fatsecret_values_are_masked():
    spans = lf.build_otlp(TRACE)["resourceSpans"][0]["scopeSpans"][0]["spans"]
    out = _attrs(spans[4])["langfuse.observation.output"]
    assert "Egg (Whole)" in out and "143" not in out and "6.3" not in out


def test_scores():
    s = lf.build_scores(TRACE, {"verdict": "pass", "reason": "ok"})
    assert [(x["name"], x["value"]) for x in s] == [("grounding", 1), ("judge", "pass")]


def test_send_posts_traces_and_scores(monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-test")
    monkeypatch.setenv("LANGFUSE_HOST", "https://lf.example")
    seen = []

    def handler(req: httpx.Request):
        seen.append((req.url.path, req.headers.get("authorization", "")[:6],
                     req.headers.get("x-langfuse-ingestion-version")))
        return httpx.Response(200, json={})

    ok = lf.send([TRACE], http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert ok
    assert seen[0] == ("/api/public/otel/v1/traces", "Basic ", "4")
    assert seen[1][0] == "/api/public/scores"


def test_send_never_raises(monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk")

    def boom(req):
        raise httpx.ConnectError("down")

    assert lf.send([TRACE], http=httpx.Client(transport=httpx.MockTransport(boom))) is False
