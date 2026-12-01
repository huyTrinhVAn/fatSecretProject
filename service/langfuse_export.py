"""Send NutriGuard traces to Langfuse, next to CloudWatch / traces.jsonl.

Uses Langfuse's OpenTelemetry endpoint over plain HTTP (no SDK):
  POST {host}/api/public/otel/v1/traces   OTLP/JSON, Basic auth (public key : secret key)
  POST {host}/api/public/scores           grounding / judge scores
The legacy /api/public/ingestion API was sunset on Langfuse Cloud on 2026-11-16.

Trace shape (one OTLP trace per request, same trace_id as CloudWatch):
  ask                      root span: question -> answer
  ├─ guardrail.*           input guards, tool sanitiser, grounding
  ├─ claude.turn.N         generation: model, tokens, stop reason
  └─ tool.<name>           tool input; output masked for fatsecret data (see below)

fatsecret Basic terms only allow storing food_id / serving_id long-term, so search and
get_food outputs are reduced to names and ids before leaving the process.

Never breaks a request: any error is printed and swallowed. Lives in service/ (not
nutriguard/) so the agent's code hash, and so the CI gate, doesn't change.
"""

import json
import os
import secrets
from datetime import datetime
from pathlib import Path

import httpx

TIMEOUT_S = 5.0


def _config() -> tuple[str, str, str] | None:
    env = dict(os.environ)
    dotenv = Path(".env")
    if not env.get("LANGFUSE_SECRET_KEY") and dotenv.exists():
        from dotenv import dotenv_values

        env = {**{k: v for k, v in dotenv_values(dotenv).items() if v}, **env}
    pk, sk = env.get("LANGFUSE_PUBLIC_KEY"), env.get("LANGFUSE_SECRET_KEY")
    host = (env.get("LANGFUSE_HOST") or env.get("LANGFUSE_BASE_URL")
            or "https://cloud.langfuse.com").strip('"').rstrip("/")
    return (pk, sk, host) if pk and sk else None


def enabled() -> bool:
    return _config() is not None


# ------------------------------------------------------------------ OTLP building
def _attr(key: str, value) -> dict:
    if isinstance(value, bool):
        v = {"boolValue": value}
    elif isinstance(value, int):
        v = {"intValue": str(value)}
    elif isinstance(value, float):
        v = {"doubleValue": value}
    elif isinstance(value, str):
        v = {"stringValue": value}
    else:
        v = {"stringValue": json.dumps(value, ensure_ascii=False)}
    return {"key": key, "value": v}


def _ns(ms_since_epoch: float) -> str:
    return str(int(ms_since_epoch * 1_000_000))


def mask_tool_output(name: str, result):
    """Keep names and ids, drop fatsecret nutrient values."""
    if result is None:
        return None
    if name == "search_foods":
        return {"results": [{"food_id": r.get("food_id"), "name": r.get("name")}
                            for r in result.get("results", [])]}
    if name == "get_food":
        return {"food_id": result.get("food_id"), "name": result.get("name"),
                "servings": [s.get("description") for s in result.get("servings", [])],
                "note": "nutrient values not exported (fatsecret storage terms)"}
    return result  # calc_totals / compare_totals: our own computed totals


def build_otlp(trace: dict) -> dict:
    trace_id = trace["trace_id"]
    end_ms = datetime.fromisoformat(trace["ts"]).timestamp() * 1000
    start_ms = end_ms - float(trace.get("latency_ms") or 0)
    root_id = secrets.token_hex(8)
    tags = trace.get("tags") or {}
    answer = trace.get("answer") or {}

    def span(name, obs_type, start, end, attrs, parent=root_id, error=None):
        s = {
            "traceId": trace_id, "spanId": secrets.token_hex(8), "parentSpanId": parent,
            "name": name, "kind": 1, "startTimeUnixNano": _ns(start),
            "endTimeUnixNano": _ns(max(end, start)),
            "attributes": [_attr("langfuse.observation.type", obs_type),
                           *[_attr(k, v) for k, v in attrs.items() if v is not None]],
            "status": {"code": 2, "message": error} if error else {"code": 1},
        }
        if error:
            s["attributes"].append(_attr("langfuse.observation.level", "ERROR"))
            s["attributes"].append(_attr("langfuse.observation.status_message", error))
        return s

    trace_tags = [f"{k}:{v}" for k, v in tags.items()]
    if trace.get("blocked_by"):
        trace_tags.append(f"blocked_by:{trace['blocked_by']}")
    root = {
        "traceId": trace_id, "spanId": root_id, "name": "ask", "kind": 2,
        "startTimeUnixNano": _ns(start_ms), "endTimeUnixNano": _ns(end_ms),
        "attributes": [
            _attr("langfuse.trace.name", "nutriguard.ask"),
            _attr("langfuse.trace.tags", trace_tags),
            _attr("langfuse.observation.type", "agent"),
            _attr("langfuse.observation.input", trace["question"]),
            _attr("langfuse.observation.output", answer.get("text") or trace.get("error")),
            _attr("langfuse.observation.metadata.model", trace.get("model") or ""),
            _attr("langfuse.observation.metadata.turns", trace.get("turns") or 0),
            _attr("langfuse.observation.metadata.blocked_by", trace.get("blocked_by") or ""),
            _attr("langfuse.observation.metadata.items", answer.get("items") or []),
            _attr("langfuse.observation.metadata.totals", answer.get("totals")),
        ],
        "status": {"code": 2, "message": trace["error"]} if trace.get("error") else {"code": 1},
    }
    spans = [root]

    for v in trace.get("guardrails") or []:
        at = start_ms if v["stage"] == "input" else end_ms - v["latency_ms"]
        spans.append(span(f"guardrail.{v['name']}", "guardrail", at, at + v["latency_ms"], {
            "langfuse.observation.output": {"passed": v["passed"], "reason": v["reason"]},
            "langfuse.observation.metadata.stage": v["stage"],
        }, error=None if v["passed"] else f"blocked: {v['reason']}"[:200]))

    for s in trace.get("spans") or []:
        st = start_ms + s["start_ms"]
        if s["type"] == "llm":
            spans.append(span(f"claude.turn.{s['turn']}", "generation", st,
                              st + s["latency_ms"], {
                "langfuse.observation.model.name": s.get("model") or trace.get("model"),
                "langfuse.observation.usage_details": {
                    "input": s["input_tokens"], "output": s["output_tokens"]},
                "langfuse.observation.metadata.stop_reason": s.get("stop_reason"),
            }))
        else:
            spans.append(span(f"tool.{s['name']}", "tool", st, st + s["latency_ms"], {
                "langfuse.observation.input": s.get("input"),
                "langfuse.observation.output": mask_tool_output(s["name"], s.get("result")),
            }, error=s.get("error")))

    return {"resourceSpans": [{
        "resource": {"attributes": [_attr("service.name", "nutriguard")]},
        "scopeSpans": [{"scope": {"name": "nutriguard"}, "spans": spans}],
    }]}


def build_scores(trace: dict, judge: dict | None = None) -> list[dict]:
    scores = []
    g = trace.get("grounding")
    if g is not None:
        scores.append({"traceId": trace["trace_id"], "name": "grounding",
                       "value": 1 if g["passed"] else 0, "dataType": "BOOLEAN",
                       "comment": f"{g['grounded']}/{g['numbers']} numbers; "
                                  f"ungrounded={g['ungrounded']}"[:500]})
    if judge and judge.get("verdict") in ("pass", "fail"):
        scores.append({"traceId": trace["trace_id"], "name": "judge",
                       "value": judge["verdict"], "dataType": "CATEGORICAL",
                       "comment": (judge.get("reason") or "")[:500]})
    return scores


# ------------------------------------------------------------------ sending
def send_scores(scores: list[dict], http: httpx.Client | None = None) -> bool:
    """Post scores only (e.g. judge verdicts added after the trace was sent)."""
    cfg = _config()
    if cfg is None or not scores:
        return False
    pk, sk, host = cfg
    client = http or httpx.Client(timeout=TIMEOUT_S)
    try:
        r = client.post(f"{host}/api/public/scores", json=scores, auth=(pk, sk))
        if r.status_code >= 300 and r.status_code != 207:
            print(f"langfuse: scores HTTP {r.status_code}: {r.text[:200]}")
            return False
        return True
    except Exception as e:
        print(f"langfuse: scores failed: {e!r}")
        return False
    finally:
        if http is None:
            client.close()


def send(traces: list[dict], judges: dict[str, dict] | None = None,
         http: httpx.Client | None = None) -> bool:
    """Send traces (+ scores). Returns True on success; never raises."""
    cfg = _config()
    if cfg is None or not traces:
        return False
    pk, sk, host = cfg
    client = http or httpx.Client(timeout=TIMEOUT_S)
    try:
        payload = {"resourceSpans": [rs for t in traces
                                     for rs in build_otlp(t)["resourceSpans"]]}
        r = client.post(f"{host}/api/public/otel/v1/traces", json=payload, auth=(pk, sk),
                        headers={"x-langfuse-ingestion-version": "4"})
        if r.status_code >= 300:
            print(f"langfuse: traces HTTP {r.status_code}: {r.text[:200]}")
            return False
        scores = [s for t in traces
                  for s in build_scores(t, (judges or {}).get(t["trace_id"]))]
        if scores:
            r = client.post(f"{host}/api/public/scores", json=scores, auth=(pk, sk))
            if r.status_code >= 300 and r.status_code != 207:
                print(f"langfuse: scores HTTP {r.status_code}: {r.text[:200]}")
        return True
    except Exception as e:  # never break the caller
        print(f"langfuse: send failed: {e!r}")
        return False
    finally:
        if http is None:
            client.close()
