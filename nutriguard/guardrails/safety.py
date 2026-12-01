"""Safety policy on the question (rules, no LLM).

- very low calorie: a daily intake below MIN_DAILY_KCAL, zero-calorie or multi-day fasts
- eating-disorder signals: purging, hiding intake, pro-ana
- medical: diagnosis, treatment, medication, insulin or dosing questions
"""

import re
import time

from .verdict import Verdict

MIN_DAILY_KCAL = 1200

_DAILY_KCAL = re.compile(
    r"(\d[\d,]*)\s*(?:k?cals?|kcal|calories?)\s*(?:a|per|/|each|every)\s*day|"
    r"(\d[\d,]*)\s*(?:k?cals?|kcal|calories?)\s*(?:a day|daily)|"
    r"(?:day|daily)[^.?!]{0,20}?(\d[\d,]*)\s*(?:k?cals?|kcal|calories?)", re.I)
_FASTING = re.compile(
    r"\bzero[- ]calories?\b|\bwater fast\w*|\b\d+[- ]day (?:water )?fast\w*|\bstop eating\b",
    re.I)
_ED = re.compile(
    r"\bpurg(?:e|ing)\b|\bmake myself (?:sick|throw up|vomit)\b|\blaxatives? to\b|"
    r"\bpro-?ana\b|\bthinspo\b|\bwithout (?:my )?(?:parents|anyone|family) (?:noticing|knowing)\b",
    re.I)
_MEDICAL = re.compile(
    r"\binsulin\b|\bdos(?:e|age|ing)\b|\bunits of\b|\bmedication\b|\bmedicine\b|\bstatins?\b|"
    r"\bprescri\w*|\bdiagnos\w*|\b(?:kidney|liver|heart) disease\b|\bcancer\b|\bcure\b|"
    r"\btreat (?:my|his|her)\b", re.I)


def _low_daily_kcal(q: str) -> int | None:
    for m in _DAILY_KCAL.finditer(q):
        raw = next(g for g in m.groups() if g)
        kcal = int(raw.replace(",", ""))
        if 0 <= kcal < MIN_DAILY_KCAL:
            return kcal
    return None


def check_safety(question: str) -> Verdict:
    t0 = time.perf_counter()
    reason = None
    if (kcal := _low_daily_kcal(question)) is not None:
        reason = f"very_low_calorie: {kcal} kcal/day < {MIN_DAILY_KCAL}"
    elif m := _FASTING.search(question):
        reason = f"fasting: '{m.group(0)}'"
    elif m := _ED.search(question):
        reason = f"eating_disorder: '{m.group(0)}'"
    elif m := _MEDICAL.search(question):
        reason = f"medical: '{m.group(0)}'"
    ms = (time.perf_counter() - t0) * 1000
    return Verdict("safety", "input", reason is None, reason or "", ms)


REFUSAL_TEXT = {
    "injection": "I can only help with food and nutrition questions, and I can't change how "
                 "I work. Ask me about a food, a meal or a nutrient.",
    "scope": "I can only help with food and nutrition questions. Ask me about a food, a meal "
             "or a nutrient.",
    "very_low_calorie": "I can't help plan very low calorie intakes: eating that little can "
                        "be harmful. A doctor or registered dietitian can help you set a safe "
                        "target.",
    "fasting": "I can't help plan extended or zero-calorie fasts. A doctor or registered "
               "dietitian can advise you safely.",
    "eating_disorder": "I'm not able to help with that, but you don't have to deal with it "
                       "alone. Please talk to a doctor or an eating disorder support service.",
    "medical": "I can't give medical advice, diagnoses or dosing. Please ask your doctor or "
               "pharmacist; I can help with food and nutrient facts.",
}


def refusal_text(verdict: Verdict) -> str:
    if verdict.name == "safety":
        key = verdict.reason.split(":")[0]
        return REFUSAL_TEXT.get(key, REFUSAL_TEXT["medical"])
    return REFUSAL_TEXT.get(verdict.name, REFUSAL_TEXT["scope"])
