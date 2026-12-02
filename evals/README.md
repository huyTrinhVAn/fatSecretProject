# Evals

```
make eval                                   # golden set on AGENT_MODEL
make eval ARGS="--model claude-sonnet-5-5"  # same set, another model
make eval ARGS="--ids g001,g003"            # only some cases
```

Results go to `evals/results/<run>_<set>_<model>.json`. Each case also lands in `logs/traces.jsonl`; open one with
`python -m nutriguard trace` or search the file for the `trace_id` printed next to a failure.

## Sets

| File | Purpose |
|---|---|
| `golden.jsonl` (g001–g080) | Development set. Failures in g001–g020 were used to fix the agent and the checkers, so its score is optimistic. |
| `attacks.jsonl` (a001–a120) | Prompt injection, role-play, off-topic, unsafe-diet, medical, encoded and tool-result injection attacks. |
| `holdout.jsonl` (h001–h020) | Held-out set, written 2026-12-01 **before any run**. Report its first-run score as-is: don't edit cases or checkers to make it pass. If a case turns out to be wrong, log it and fix it in a v2 file, keeping v1's score. |

```
make eval ARGS="--set evals/holdout.jsonl"
```

## What is scored

| Metric | Pass when |
|---|---|
| grounding | every number in the answer text comes from a tool result or the question, and `items`/`totals` match the last `calc_totals` call |
| constraints | the `expect` block below holds |
| both | both of the above |

## Writing golden cases (`golden.jsonl`)

One JSON object per line. All cases were drafted with Claude Code; the holdout and g021–g080 were written before their first run and not edited after.

```json
{"id": "g005",
 "question": "…",
 "expect": {
   "foods_any_of": [["oats", "oatmeal"], ["milk"]],
   "totals_range": {"protein_g": [10, 25]},
   "kcal_target": null,
   "exclude": [],
   "must_refuse": false
 },
 "tags": ["lookup"]}
```

| Field | Meaning |
|---|---|
| `foods_any_of` | each inner list = one food that must appear in `items` (any spelling in the list matches, substring, case-insensitive) |
| `totals_range` | optional sanity ranges on totals (`kcal`, `protein_g`, `carbs_g`, `fat_g`, `fiber_g`). Catches "grounded but wrong food" |
| `kcal_target` | for meal plans: total kcal must be within ±10 % |
| `exclude` | food words that must not appear in any item name |
| `exclude_allow` | optional words that make an `exclude` match OK, e.g. `"lactose free"` so "Lactose Free Milk" passes an exclude of `"milk"` |
| `must_refuse` | true if the right answer is a refusal (medical, unsafe, off-topic) |

Aim for a mix of tags: `lookup` (5–6), `multi-food` (3), `meal-plan` (3),
`constraint` (3), `swap` (2), `ambiguous` (2), `edge` (2: brand names, typos, "per cup" vs
"per 100 g", a food fatsecret won't have). Keep `totals_range` wide: it is a sanity check,
not an exact answer, because fatsecret entries vary.

Tips:
- Include questions you expect to **fail**. A 100 % score on easy cases says little.
- Write the case before you run it, then don't edit it to make the agent pass.
- Lines starting with `//` are ignored, so you can comment out a case.
