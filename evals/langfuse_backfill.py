"""Backfill local traces (logs/traces.jsonl) to Langfuse, with judge verdicts as scores.

python -m evals.langfuse_backfill            # send everything not sent yet
python -m evals.langfuse_backfill --dry-run  # just count

Sent trace ids are remembered in logs/langfuse_sent.txt so nothing is sent twice.
No API cost: only reads saved traces.
"""

import argparse
import json
import sys
from pathlib import Path

from nutriguard.tracing import read_traces
from service import langfuse_export as lf

SENT = Path("logs/langfuse_sent.txt")
BATCH = 25


def judge_map() -> dict[str, dict]:
    out = {}
    for f in Path("evals/results").glob("*.judged.json"):
        for row in json.loads(f.read_text(encoding="utf-8"))["cases"]:
            if row.get("judge"):
                out[row["trace_id"]] = row["judge"]
    return out


def send_new(quiet: bool = False) -> int:
    """Send traces not sent yet (called at the end of each eval run). Returns count."""
    if not lf.enabled():
        return 0
    sent = set(SENT.read_text(encoding="utf-8").split()) if SENT.exists() else set()
    todo = [t for t in read_traces() if t["trace_id"] not in sent]
    n = 0
    for i in range(0, len(todo), BATCH):
        batch = todo[i:i + BATCH]
        if lf.send(batch):
            n += len(batch)
            with SENT.open("a", encoding="utf-8") as f:
                f.write("".join(t["trace_id"] + "\n" for t in batch))
    if not quiet:
        print(f"langfuse: sent {n}/{len(todo)} new traces")
    return n


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    if not lf.enabled():
        sys.exit("LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY not set")
    sent = set(SENT.read_text(encoding="utf-8").split()) if SENT.exists() else set()
    todo = [t for t in read_traces() if t["trace_id"] not in sent]
    judges = judge_map()
    print(f"{len(todo)} traces to send ({len(sent)} already sent), "
          f"{sum(t['trace_id'] in judges for t in todo)} with a judge verdict")
    if args.dry_run:
        return 0
    ok = 0
    for i in range(0, len(todo), BATCH):
        batch = todo[i:i + BATCH]
        if lf.send(batch, judges):
            ok += len(batch)
            with SENT.open("a", encoding="utf-8") as f:
                f.write("".join(t["trace_id"] + "\n" for t in batch))
        print(f"  {min(i + BATCH, len(todo))}/{len(todo)}")
    print(f"sent {ok}/{len(todo)}")
    return 0 if ok == len(todo) else 1


if __name__ == "__main__":
    sys.exit(main())
