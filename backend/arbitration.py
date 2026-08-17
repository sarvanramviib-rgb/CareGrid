"""Transparent prototype arbitration policy; it never allocates ICU beds."""

from __future__ import annotations

from math import isclose, isnan
from typing import Any
from .tiebreak import resolve_tie

SEVERITY_WEIGHT = 0.50
OUTCOME_WEIGHT = 0.30
WAITING_WEIGHT = 0.20
WAITING_TIME_REFERENCE_MINUTES = 120.0
NEAR_TIE_THRESHOLD = 1.0
# Observed ranges in the supplied training dataset, not clinical reference ranges.
SAPS_I_DATASET_RANGE = (-1.0, 34.0)
SOFA_DATASET_RANGE = (-1.0, 22.0)


def prototype_policy_weights(weights: dict[str, float] | None = None) -> dict[str, float]:
    policy = {"severity_weight": SEVERITY_WEIGHT, "outcome_weight": OUTCOME_WEIGHT,
              "waiting_weight": WAITING_WEIGHT}
    if weights:
        policy.update(weights)
    if any(not 0 <= float(value) <= 1 for value in policy.values()):
        raise ValueError("Prototype policy weights must each be between 0 and 1.")
    if not isclose(sum(float(value) for value in policy.values()), 1.0, abs_tol=1e-9):
        raise ValueError("Prototype policy weights must sum to 1.0.")
    return {name: float(value) for name, value in policy.items()}


def _usable(value: Any) -> bool:
    try:
        return value is not None and not isnan(float(value)) and float(value) != -1
    except (TypeError, ValueError):
        return False


def _normalize_observed(value: float, observed_range: tuple[float, float]) -> float:
    low, high = observed_range
    return min(max((float(value) - low) / (high - low) * 100, 0), 100)


def calculate_severity_score(severity: float | None = None, saps_i: float | None = None,
                             sofa: float | None = None) -> dict[str, float | None | str]:
    """Use documented dataset-range transforms; a supplied severity is a transparent fallback."""
    saps_score = _normalize_observed(saps_i, SAPS_I_DATASET_RANGE) if _usable(saps_i) else None
    sofa_score = _normalize_observed(sofa, SOFA_DATASET_RANGE) if _usable(sofa) else None
    available = [(0.60, saps_score), (0.40, sofa_score)]
    available = [(weight, score) for weight, score in available if score is not None]
    if available:
        severity_score = sum(weight * score for weight, score in available) / sum(weight for weight, _ in available)
        fallback = "SAPS-I/SOFA observed-dataset range normalization"
    elif severity is not None:
        severity_score = float(severity)
        if not 0 <= severity_score <= 100:
            raise ValueError("severity must be between 0 and 100.")
        fallback = "Application-provided prototype severity signal; SAPS-I and SOFA unavailable"
    else:
        raise ValueError("Provide severity, SAPS-I, or SOFA for the prototype severity signal.")
    return {"severity_score": round(severity_score, 2), "saps_score": None if saps_score is None else round(saps_score, 2),
            "sofa_score": None if sofa_score is None else round(sofa_score, 2), "method": fallback}


def calculate_waiting_score(waiting_minutes: float, reference_minutes: float = WAITING_TIME_REFERENCE_MINUTES) -> float:
    if reference_minutes <= 0:
        raise ValueError("Prototype waiting-time normalization reference must be positive.")
    if float(waiting_minutes) < 0:
        raise ValueError("waiting_minutes must be zero or greater.")
    return round(min(float(waiting_minutes) / reference_minutes, 1) * 100, 2)


def calculate_priority_score(patient: dict[str, Any], weights: dict[str, float] | None = None) -> dict[str, Any]:
    policy = prototype_policy_weights(weights)
    severity = calculate_severity_score(patient.get("severity"), patient.get("SAPS-I", patient.get("saps_i")), patient.get("SOFA", patient.get("sofa")))
    risk = float(patient["model_estimated_outcome_risk"])
    if not 0 <= risk <= 1:
        raise ValueError("model_estimated_outcome_risk must be between 0 and 1.")
    waiting_score = calculate_waiting_score(patient["waiting_minutes"])
    risk_score = risk * 100
    contributions = {"severity": round(severity["severity_score"] * policy["severity_weight"], 2),
                     "outcome_risk": round(risk_score * policy["outcome_weight"], 2),
                     "waiting": round(waiting_score * policy["waiting_weight"], 2)}
    priority_score = round(sum(contributions.values()), 2)
    trace = {"inputs": {"severity": patient.get("severity"), "saps_i": patient.get("SAPS-I", patient.get("saps_i")),
                        "sofa": patient.get("SOFA", patient.get("sofa")), "ml_outcome_risk": risk,
                        "waiting_minutes": patient["waiting_minutes"]},
             "normalized": {"severity_score": severity["severity_score"], "ml_outcome_risk_score": round(risk_score, 2),
                            "waiting_score": waiting_score}, "weights": {"severity": policy["severity_weight"],
                            "outcome_risk": policy["outcome_weight"], "waiting": policy["waiting_weight"]},
             "contributions": contributions, "priority_score": priority_score}
    return {**patient, **severity, "ml_outcome_risk": risk, "ml_outcome_risk_score": round(risk_score, 2), "waiting_score": waiting_score,
            "contributions": contributions, "priority_score": priority_score, "policy": policy, "decision_trace": trace}


def detect_near_tie(ranked_patients: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pairs = []
    for higher, lower in zip(ranked_patients, ranked_patients[1:]):
        difference = round(abs(higher["priority_score"] - lower["priority_score"]), 2)
        if difference < NEAR_TIE_THRESHOLD:
            # This helper is also used by the score-only compatibility tests. Full
            # arbitration rows always include the fields needed for a resolution.
            if all(key in higher and key in lower for key in ("severity", "waiting_minutes", "arrival_timestamp")):
                pair = resolve_tie(higher, lower)
            else:
                pair = {"patient_a": higher["patient_id"], "patient_b": lower["patient_id"],
                        "score_difference": difference, "near_tie": True, "tie_break_applied": False}
            pairs.append(pair)
            higher["near_tie"] = lower["near_tie"] = True
            higher.setdefault("near_tie_pairs", []).append(pair)
            lower.setdefault("near_tie_pairs", []).append(pair)
    return pairs


def rank_patients(patients: list[dict[str, Any]], weights: dict[str, float] | None = None) -> dict[str, Any]:
    ranked = [calculate_priority_score(patient, weights) for patient in patients]
    ranked.sort(key=lambda patient: patient["priority_score"], reverse=True)
    # A near-tie has a deterministic, transparent secondary ordering. Multiple passes
    # handle a contiguous cluster without introducing randomness.
    for _ in range(len(ranked)):
        changed = False
        for index in range(len(ranked) - 1):
            higher, lower = ranked[index], ranked[index + 1]
            if abs(higher["priority_score"] - lower["priority_score"]) < NEAR_TIE_THRESHOLD:
                resolution = resolve_tie(higher, lower)
                if resolution["winner"] == lower["patient_id"]:
                    ranked[index], ranked[index + 1] = lower, higher
                    changed = True
        if not changed:
            break
    for index, patient in enumerate(ranked, start=1):
        patient["rank"] = index
        patient["near_tie"] = False
        patient["near_tie_pairs"] = []
        patient["tie_break_applied"] = False
        patient["tie_break_reason"] = "Not required"
    near_ties = detect_near_tie(ranked)
    for tie in near_ties:
        for patient in ranked:
            if patient["patient_id"] in (tie["patient_a"], tie["patient_b"]):
                patient["tie_break_applied"] = True
                patient["tie_break_reason"] = tie["tie_break_reason"]
    return {"patients": ranked, "policy": prototype_policy_weights(weights), "near_tie_threshold": NEAR_TIE_THRESHOLD,
            "near_ties": near_ties, "near_ties_detected": len(near_ties), "tie_breaks_applied": len(near_ties),
            "allocation_notice": "ML-assisted prototype decision support only; final allocation remains with the treating clinician."}
