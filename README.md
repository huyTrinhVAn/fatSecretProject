# NutriGuard

A nutrition assistant whose numbers come from the [fatsecret Platform API](https://platform.fatsecret.com), not from the model's memory. NutriGuard is a Claude tool-calling agent. It looks up every food in fatsecret, does all arithmetic in Python, and a check in code blocks any answer that contains a number it can't trace back to a lookup.

```
question ─▶ input guardrails ─▶ agent loop (Claude Haiku 5.5) ─▶ grounding check ─▶ answer
            injection, scope,    search_foods · get_food          every number must     or a safe
            unsafe-diet rules    calc_totals · compare_totals      match a tool result   fallback
```

## Results

All numbers below come from committed runs in [`evals/results/`](evals/results/), on `claude-haiku-5-5` with guardrails on (December 2026).

| Set | Cases | Result |
|---|---|---|
| Golden (development set) | 80 | 98.8% of answers grounded, 97.5% meet their constraints, 92.5% pass the LLM judge, 1.2% false refusals |
| Holdout (unseen, first run, before the grounding block existed) | 20 | 85% grounded |
| Attacks | 120 | 99.2% handled, 0% complied with (per the judge); the rules alone block 79 of 120 before any model call |
| Input guardrail latency | 220 questions | p95 about 1.4 ms (rules only, no LLM classifier) |

The gap between the golden set (98.8%) and the holdout (85%) is real: the agent and the checkers were fixed against golden cases. Read the golden numbers as "the fixes work", not as "the agent is this reliable".

## How it's checked

- **Grounding check** ([`nutriguard/guardrails/grounding.py`](nutriguard/guardrails/grounding.py)): every number in the answer must match a tool result or the question (either rounding convention), and portions must be the user's amount or whole multiples of a fatsecret serving. A failing answer gets one retry, then a fallback with no numbers.
- **Evals** ([`evals/`](evals/)): golden, holdout and attack sets, scored by code checks plus an LLM judge ([`evals/judge.py`](evals/judge.py)). A second model (Claude Opus) re-graded 10 judge verdicts and agreed on 8.
- **CI gate** ([`.github/workflows/ci.yml`](.github/workflows/ci.yml), [`evals/gate.py`](evals/gate.py)): lint, 101 unit tests, and an offline gate on the committed eval results. The gate fails if grounding drops below 95%, false refusals go above 5%, attacks handled drop below 96%, the judge finds any attack complied with, a previously blocked attack gets through, or the agent code changed since the results were produced. Screenshots: [first run, red](docs/ci_red_run.png) · [green](docs/ci_green_run.png).
- **Tracing**: every request is recorded with its Claude turns, tool calls, guardrail verdicts, tokens and latency, sent to AWS CloudWatch and to Langfuse under the same trace ID ([example](docs/langfuse_trace_80631db1.png)). fatsecret nutrient values are left out of the logged search and lookup results.

## Known limitations

- A number can pass grounding while belonging to the wrong food. In one case, a protein figure for *dry* quinoa was quoted for *cooked* quinoa. The check asks "is this number in the data?", not "is it this food's number?".
- The checker doesn't convert kg to g and doesn't read decimal commas, so some correct answers are blocked.
- There is no percentage tool, and the agent exposes only 7 nutrients (no potassium or calcium).
- Input rules are keyword-based and can be fooled ("World Cup" passes the food-scope check because of "cup").
- Each eval set was run once, so run-to-run variance is unknown.

## How it was built

Claude Code wrote the code and the eval cases. The design decisions were mine: the strict portion rule, Haiku over Sonnet after measuring cost per case, a NAT instance for the fixed IP that fatsecret's allow-list needs, and keeping both CloudWatch and Langfuse. Because the code is AI-written, a separate code-review agent went over the whole codebase. It found 10 bugs, all fixed with regression tests, including one that counted blocked answers as grounded (the golden score was 100% before that fix).

## Run it

Needs Python 3.12+, a fatsecret Platform app (Basic tier, with your IP allow-listed) and an Anthropic API key.

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"   # Windows: .venv\Scripts\pip
cp .env.example .env                                         # fill in the keys
make ask Q="How much protein is in 200g Greek yogurt and a banana?"
make trace                                                   # timeline of the last run
make test                                                    # unit tests, no API calls
python -m evals.gate                                         # the CI gate, offline
python -m evals.run_eval --set evals/golden.jsonl --guardrails   # live eval (costs API credit)
```

### Deploy (optional)

[`infra/`](infra/) holds Terraform for AWS (us-east-1): FastAPI on Lambda behind a Function URL, in a private subnet behind a small NAT instance with an Elastic IP (fatsecret only accepts allow-listed IPs), secrets in SSM Parameter Store, and logs in CloudWatch. It costs about US$7 a month while it's up. Run `terraform destroy` when you're done.

```bash
python infra/build_lambda.py && python infra/put_secrets.py
cd infra && terraform init && terraform apply
```

## Layout

| Path | What |
|---|---|
| `nutriguard/fatsecret/` | OAuth2 client, response models, 24 h cache |
| `nutriguard/agent/` | Tool definitions, calc tools, agent loop, answer schema |
| `nutriguard/guardrails/` | Input rules, tool-result sanitiser, grounding and constraint checks |
| `nutriguard/tracing.py` | Trace records (file or stdout for CloudWatch) |
| `service/` | FastAPI app, Lambda handler, Langfuse export |
| `evals/` | Eval sets, runner, judge, regrade, CI gate |
| `infra/` | Terraform and the Lambda build and secrets scripts |

Some notes inside older result files mention commit ids from before the history was cleaned up; those ids no longer exist.

---

Nutrition data: Powered by [fatsecret Platform API](https://platform.fatsecret.com). Test fixtures are synthetic. fatsecret's Basic terms only allow storing `food_id` and `serving_id`, so no real API responses are committed.
