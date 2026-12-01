"""CLI.

python -m nutriguard ask "How much protein is in 200g Greek yogurt and a banana?"
python -m nutriguard trace            # timeline of the last traced run
"""

import argparse
import json
import sys

import anthropic

from nutriguard import tracing
from nutriguard.agent import run_agent
from nutriguard.agent.tools import Toolbox
from nutriguard.config import get_settings
from nutriguard.fatsecret import DiskCache, FatSecretClient
from nutriguard.guardrails.grounding import grounding_of
from nutriguard.guardrails.pipeline import run_guarded


def build(no_cache: bool = False):
    s = get_settings()
    cache = None if no_cache else DiskCache(s.cache_dir, s.cache_ttl_hours)
    fs = FatSecretClient(s.fatsecret_client_id, s.fatsecret_client_secret, cache=cache)
    claude = (
        anthropic.Anthropic(api_key=s.anthropic_api_key)
        if s.anthropic_api_key
        else anthropic.Anthropic()
    )
    return s, fs, claude


def cmd_ask(args) -> int:
    s, fs, claude = build(args.no_cache)
    model = args.model or s.agent_model
    kwargs = dict(model=model, effort=s.agent_effort, fallbacks=s.agent_fallbacks,
                  max_turns=s.agent_max_turns)
    if args.no_guardrails:
        res = run_agent(args.question, claude, Toolbox(fs), **kwargs)
    else:
        res = run_guarded(args.question, claude, fs, **kwargs)
    grounding = grounding_of(res)
    trace = tracing.record(res, grounding,
                           tags={"source": "cli", "guardrails": not args.no_guardrails})

    if args.json:
        print(json.dumps(trace, indent=2, ensure_ascii=False))
        return 0 if res.answer else 1

    print(tracing.format_trace(trace))
    if res.answer and res.answer.items:
        print("\nItems:")
        for it in res.answer.items:
            amount = (f"{it.grams:g} g" if it.grams is not None
                      else f"{it.servings:g} x serving {it.serving_id}")
            print(f"  - {it.name} ({it.food_id}): {amount}")
    if res.answer and res.answer.totals:
        print("Totals:", res.answer.totals.model_dump())
    print(f"\nfatsecret_api_calls={fs.api_calls}  trace saved to {tracing.DEFAULT_PATH}")
    return 0 if res.answer else 1


def cmd_trace(args) -> int:
    path = tracing.DEFAULT_PATH
    if not path.exists():
        print("no traces yet")
        return 1
    for t in list(tracing.read_traces(path))[-args.last:]:
        print(tracing.format_trace(t))
        print("-" * 80)
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="nutriguard")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask", help="answer one question end to end (live APIs)")
    a.add_argument("question")
    a.add_argument("--model", help="override AGENT_MODEL")
    a.add_argument("--json", action="store_true", help="print the full trace as JSON")
    a.add_argument("--no-cache", action="store_true")
    a.add_argument("--no-guardrails", action="store_true", help="agent only, for comparison")
    a.set_defaults(func=cmd_ask)
    t = sub.add_parser("trace", help="show recent traces")
    t.add_argument("--last", type=int, default=1)
    t.set_defaults(func=cmd_trace)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
