"""Manual tool-use loop.

A hand-written loop (not the SDK tool runner) so every LLM call, tool call and exact tool
result is recorded: grounding checks and traces read `RunResult`.
"""

import json
import time
from dataclasses import dataclass, field

from pydantic import ValidationError

from .prompts import SYSTEM_PROMPT
from .schema import ANSWER_JSON_SCHEMA, Answer
from .tools import TOOL_DEFS, Toolbox, ToolError

FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Haiku models have no server-side refusal fallback; sending the parameter would fail.
NO_FALLBACK_PREFIXES = ("claude-haiku",)
MAX_REPAIRS = 1


def fallbacks_supported(model: str) -> bool:
    return not model.startswith(NO_FALLBACK_PREFIXES)


@dataclass
class ToolCall:
    name: str
    input: dict
    result: dict | None
    error: str | None
    latency_ms: float
    start_ms: float = 0.0  # offset from run start
    turn: int = 0


@dataclass
class LLMCall:
    turn: int
    start_ms: float
    latency_ms: float
    input_tokens: int
    output_tokens: int
    stop_reason: str | None
    model: str | None


@dataclass
class RunResult:
    question: str
    answer: Answer | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    llm_calls: list[LLMCall] = field(default_factory=list)
    turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    stop_reason: str | None = None
    error: str | None = None
    model: str | None = None
    latency_ms: float = 0.0
    raw_final_text: str | None = None  # kept when the final answer fails to parse
    repairs: int = 0  # times the model was asked to fix an invalid final answer
    guardrails: list[dict] = field(default_factory=list)  # verdicts, in order
    blocked_by: str | None = None  # guardrail that blocked the request or the answer


def _final_text(content) -> str:
    return "".join(b.text for b in content if getattr(b, "type", None) == "text")


def run_agent(
    question: str,
    client,
    toolbox: Toolbox,
    model: str,
    effort: str = "medium",
    fallbacks: str = "default",
    max_turns: int = 8,
    answer_check=None,
    max_answer_retries: int = 1,
) -> RunResult:
    """Answer one question. `client` is an anthropic.Anthropic (or a test fake).

    answer_check(result) -> str | None is called on each valid final answer. If it returns
    feedback, the model gets it as a user message and one more try (output guardrail).
    """
    answer_retries = 0
    start = time.perf_counter()

    def now_ms() -> float:
        return (time.perf_counter() - start) * 1000

    result = RunResult(question=question, model=model)
    messages: list = [{"role": "user", "content": question}]

    extra = {}
    if fallbacks == "default" and fallbacks_supported(model):
        extra = {"betas": [FALLBACK_BETA], "fallbacks": "default"}

    for turn in range(1, max_turns + 1):
        result.turns = turn
        t0 = now_ms()
        resp = client.beta.messages.create(
            model=model,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            tools=TOOL_DEFS,
            messages=messages,
            output_config={
                "effort": effort,
                "format": {"type": "json_schema", "schema": ANSWER_JSON_SCHEMA},
            },
            **extra,
        )
        served_by = getattr(resp, "model", model)
        result.llm_calls.append(
            LLMCall(
                turn=turn,
                start_ms=t0,
                latency_ms=now_ms() - t0,
                input_tokens=resp.usage.input_tokens,
                output_tokens=resp.usage.output_tokens,
                stop_reason=resp.stop_reason,
                model=served_by,
            )
        )
        result.input_tokens += resp.usage.input_tokens
        result.output_tokens += resp.usage.output_tokens
        result.stop_reason = resp.stop_reason
        result.model = served_by

        if resp.stop_reason == "refusal":
            result.error = "model refused"
            break

        if resp.stop_reason == "pause_turn":
            messages.append({"role": "assistant", "content": resp.content})
            continue

        if resp.stop_reason == "tool_use":
            messages.append({"role": "assistant", "content": resp.content})
            tool_results = []
            for block in resp.content:
                if getattr(block, "type", None) != "tool_use":
                    continue
                t1 = now_ms()
                try:
                    out, err = toolbox.run(block.name, dict(block.input)), None
                except ToolError as e:
                    out, err = None, str(e)
                result.tool_calls.append(
                    ToolCall(block.name, dict(block.input), out, err, now_ms() - t1, t1, turn)
                )
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": json.dumps(out) if err is None else f"Error: {err}",
                        **({"is_error": True} if err else {}),
                    }
                )
            # all results in one user message (keeps parallel tool calls working)
            messages.append({"role": "user", "content": tool_results})
            continue

        if resp.stop_reason == "end_turn":
            text = _final_text(resp.content)
            try:
                result.answer = Answer.model_validate_json(text)
                result.error = None
                feedback = answer_check(result) if answer_check else None
                if feedback and answer_retries < max_answer_retries:
                    answer_retries += 1
                    messages.append({"role": "assistant", "content": resp.content})
                    messages.append({"role": "user", "content": feedback})
                    continue
                break
            except ValidationError as e:
                result.raw_final_text = text
                problems = "; ".join(err["msg"] for err in e.errors()[:3])
                result.error = f"final answer invalid: {problems}"
                if result.repairs >= MAX_REPAIRS:
                    break
                # one repair turn: show the model what was wrong and ask again
                result.repairs += 1
                messages.append({"role": "assistant", "content": resp.content})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Your final answer was invalid: {problems}. Send the final JSON "
                            "again, fixed. Use only numbers from the tool results."
                        ),
                    }
                )
                continue

        # max_tokens or anything unexpected
        result.error = f"stopped: {resp.stop_reason}"
        break
    else:
        result.error = f"no final answer after {max_turns} turns"

    result.latency_ms = now_ms()
    return result
