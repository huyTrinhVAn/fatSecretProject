"""FastAPI app.

POST /ask   {"question": "..."}  header x-api-key  -> guarded agent answer
GET  /health
GET  /       short page with the fatsecret attribution (required on the Basic tier)

Every request is traced with TRACE_SINK (stdout on Lambda -> CloudWatch Logs).
"""

import hmac
import os
from functools import lru_cache

import anthropic
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from nutriguard import tracing
from nutriguard.config import get_settings
from nutriguard.fatsecret import DiskCache, FatSecretClient
from nutriguard.guardrails.grounding import check_grounding
from nutriguard.guardrails.pipeline import run_guarded
from service import langfuse_export

ATTRIBUTION = '<a href="https://platform.fatsecret.com">Powered by fatsecret Platform API</a>'
MAX_QUESTION_CHARS = 1000

app = FastAPI(title="NutriGuard", version="0.1.0",
              description=f"Nutrition answers grounded in fatsecret data. {ATTRIBUTION}")


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=MAX_QUESTION_CHARS)


class AskOut(BaseModel):
    answer: str
    refused: bool
    blocked_by: str | None
    items: list[dict]
    totals: dict | None
    grounded: bool | None
    trace_id: str
    attribution: str = "Powered by fatsecret Platform API (https://platform.fatsecret.com)"


@lru_cache
def clients():
    s = get_settings()
    cache = DiskCache(s.cache_dir, s.cache_ttl_hours)
    fs = FatSecretClient(s.fatsecret_client_id, s.fatsecret_client_secret, cache=cache)
    claude = anthropic.Anthropic(api_key=s.anthropic_api_key) if s.anthropic_api_key \
        else anthropic.Anthropic()
    return s, fs, claude


def require_api_key(x_api_key: str = Header(default="")) -> None:
    expected = os.environ.get("NUTRIGUARD_API_KEY", "")
    if not expected:
        raise HTTPException(503, "service API key not configured")
    if not hmac.compare_digest(x_api_key.encode(), expected.encode()):
        raise HTTPException(401, "missing or wrong x-api-key")


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return (
        "<h1>NutriGuard</h1><p>Nutrition answers where every number comes from the "
        f"fatsecret database. POST /ask with an x-api-key header.</p><p>{ATTRIBUTION}</p>"
    )


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.post("/ask", response_model=AskOut, dependencies=[Depends(require_api_key)])
def ask(body: AskIn) -> AskOut:
    s, fs, claude = clients()
    run = run_guarded(body.question, claude, fs, model=s.agent_model, effort=s.agent_effort,
                      fallbacks=s.agent_fallbacks, max_turns=s.agent_max_turns)
    g = check_grounding(run) if run.answer and not run.answer.refused else None
    trace = tracing.record(run, g, tags={"source": "api"})  # CloudWatch (stdout)
    langfuse_export.send([trace])  # Langfuse too, same trace_id; never raises
    a = run.answer
    if a is None:
        raise HTTPException(502, f"agent failed: {run.error}  (trace {trace['trace_id']})")
    return AskOut(
        answer=a.text,
        refused=a.refused,
        blocked_by=run.blocked_by,
        items=[i.model_dump() for i in a.items],
        totals=a.totals.model_dump() if a.totals else None,
        grounded=None if g is None else g.passed,
        trace_id=trace["trace_id"],
    )
