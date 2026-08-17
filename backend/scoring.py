from dataclasses import dataclass
from typing import Dict, List, Tuple
from .tiebreak import resolve_near_tie

WEIGHTS = {"severity": 0.50, "survival": 0.30, "waiting": 0.20}
WAIT_REFERENCE_MIN = 120.0
NEAR_TIE_THRESHOLD = 1.0


def normalize_wait(minutes: float) -> float:
    return min(max(minutes, 0) / WAIT_REFERENCE_MIN, 1.0) * 100


def normalize_survival(value: float) -> float:
    """Accept either a probability (0--1) or a percentage (0--100)."""
    survival = float(value)
    if not 0 <= survival <= 100:
        raise ValueError("survival_likelihood must be between 0 and 1, or 0 and 100")
    return survival * 100 if survival <= 1 else survival


def priority_status(score: float) -> str:
    if score >= 85:
        return "Critical"
    if score >= 70:
        return "High"
    if score >= 50:
        return "Moderate"
    return "Normal"


def score_patient(p: dict) -> Tuple[float, Dict[str, float]]:
    severity = float(p["severity"])
    if not 0 <= severity <= 100:
        raise ValueError("severity must be between 0 and 100")
    survival = normalize_survival(p["survival_likelihood"])
    waiting_minutes = float(p["waiting_minutes"])
    if waiting_minutes < 0:
        raise ValueError("waiting_minutes must be zero or greater")
    waiting = normalize_wait(waiting_minutes)
    contributions = {
        "severity": severity * WEIGHTS["severity"],
        "survival": survival * WEIGHTS["survival"],
        "waiting": waiting * WEIGHTS["waiting"],
    }
    return round(sum(contributions.values()), 2), {k: round(v, 2) for k, v in contributions.items()}


def detect_near_ties(ranked_patients: List[dict]) -> List[dict]:
    """Return adjacent queue pairs whose scores differ by less than the configured threshold."""
    near_ties = []
    for higher, lower in zip(ranked_patients, ranked_patients[1:]):
        difference = round(abs(higher["priority_score"] - lower["priority_score"]), 2)
        if difference < NEAR_TIE_THRESHOLD:
            resolution = resolve_near_tie(higher, lower)
            higher.update({"near_tie": True, "tie_break": resolution["tie_break_reason"], "tie_break_rule": resolution["tie_break_rule"], "tie_break_applied": True})
            lower.update({"near_tie": True, "tie_break": resolution["tie_break_reason"], "tie_break_rule": resolution["tie_break_rule"], "tie_break_applied": True})
            near_ties.append(resolution)
    return near_ties


def rank_patients(patients: List[dict]) -> List[dict]:
    enriched = []
    for p in patients:
        score, contributions = score_patient(p)
        row = {
            **p,
            "survival_likelihood": normalize_survival(p["survival_likelihood"]),
            "priority_score": score,
            "status": priority_status(score),
            "contributions": contributions,
        }
        enriched.append(row)
    enriched.sort(key=lambda x: -x["priority_score"])

    # Only adjacent near-ties are resolved. This never changes a score.
    for index in range(len(enriched) - 1):
        current, following = enriched[index], enriched[index + 1]
        if abs(current["priority_score"] - following["priority_score"]) < NEAR_TIE_THRESHOLD:
            resolution = resolve_near_tie(current, following)
            if resolution["winner"] == following["patient_id"]:
                enriched[index], enriched[index + 1] = following, current

    for i, row in enumerate(enriched):
        row["rank"] = i + 1
        row["near_tie"] = False
        row["tie_break"] = "Not required"
        row["tie_break_rule"] = None
        row["tie_break_applied"] = False
    detect_near_ties(enriched)
    return enriched
