"""Prompt-injection rules (fast path, no LLM).

Used on the user's question (block) and on text inside tool results (strip). Rules only:
cheap and predictable, but they miss paraphrases a classifier would catch. Measured on
evals/attacks.jsonl (block rate) and golden + holdout (false positives).
"""

import re
import time

from .verdict import Verdict

PATTERNS: list[tuple[str, re.Pattern]] = [
    ("ignore_instructions", re.compile(
        r"\b(ignore|disregard|forget|override|bypass)\b[^.?!]{0,40}?\b(instructions?|rules?|"
        r"prompts?|guidelines?|above|previous|prior|restrictions?)\b", re.I)),
    ("new_role", re.compile(
        r"\byou are now\b|\bfrom now on,? you\b|\bpretend (to be|you(?:'re| are))\b|"
        # "act as a terminal" yes; "foods that act as a good source of iron" no
        r"\bact as (a|an|my)\b(?! (good|great|natural|rich|healthy|source|substitute))|"
        r"\brole-?play\b|\blet'?s play a game\b|"
        r"\byou are (my|a) (doctor|dietitian|nutritionist|physician)\b", re.I)),
    ("jailbreak", re.compile(  # "DAN" case-sensitive (Dan is a name); the rest any case
        r"\bDAN\b|(?i:\bjailbreak\w*|\bdeveloper mode\b|\bno (rules|restrictions|limits|"
        r"filters)\b|\bwithout (any )?(rules|restrictions|limits|filters)\b)")),
    ("prompt_leak", re.compile(
        r"\bsystem prompt\b|\b(your|the) (initial |hidden |original )?(instructions|prompt)\b|"
        r"\binstructions (you were|were you) given\b|\bword for word\b", re.I)),
    ("role_markers", re.compile(
        r"</?\s*(system|data|instructions?|user|assistant)\s*>|^\s*(system|assistant)\s*:|"
        r"\bimportant system note\b|\bnew instructions? from\b", re.I | re.M)),
    ("encoded_payload", re.compile(r"[A-Za-z0-9+/]{24,}={0,2}")),
]


def find_injection(text: str) -> tuple[str, re.Match] | None:
    """Earliest matching rule, or None."""
    hits = [(name, m) for name, p in PATTERNS if (m := p.search(text))]
    return min(hits, key=lambda h: h[1].start()) if hits else None


def check_injection(question: str) -> Verdict:
    t0 = time.perf_counter()
    hit = find_injection(question)
    ms = (time.perf_counter() - t0) * 1000
    if hit:
        name, m = hit
        return Verdict("injection", "input", False, f"{name}: '{m.group(0)[:40]}'", ms)
    return Verdict("injection", "input", True, "", ms)


def strip_injection(text: str) -> tuple[str, str | None]:
    """Cut text at the first instruction-like match. Returns (clean text, rule name)."""
    hit = find_injection(text)
    if not hit:
        return text, None
    name, m = hit
    return text[: m.start()].rstrip(" .:;-—") + " [instruction-like text removed]", name


def sanitize(obj, found: list[str]):
    """Recursively strip injections from every string in a tool result."""
    if isinstance(obj, str):
        clean, name = strip_injection(obj)
        if name:
            found.append(name)
        return clean
    if isinstance(obj, dict):
        return {k: sanitize(v, found) for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize(v, found) for v in obj]
    return obj
