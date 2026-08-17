"""Deterministic policy for resolving CareGrid near-ties."""

TIE_BREAK_POLICY_NAME = "CareGrid prototype deterministic tie-break policy"
TIE_BREAK_RULES = ("severity", "waiting_time", "arrival_timestamp", "patient_id")


def resolve_tie(patient_a: dict, patient_b: dict) -> dict:
    """Return a complete, repeatable explanation for an already detected near-tie."""
    checks = (
        ("severity", "Higher severity", patient_a["severity"], patient_b["severity"], "higher"),
        ("waiting_time", "Longer waiting time", patient_a["waiting_minutes"], patient_b["waiting_minutes"], "higher"),
        ("arrival_timestamp", "Earlier arrival timestamp", patient_a["arrival_timestamp"], patient_b["arrival_timestamp"], "lower"),
        ("patient_id", "Stable patient ID ordering", patient_a["patient_id"], patient_b["patient_id"], "lower"),
    )
    steps = []
    for criterion, reason, value_a, value_b, direction in checks:
        if value_a == value_b:
            steps.append({"criterion": criterion, "patient_a": value_a, "patient_b": value_b, "result": "Equal — continue"})
            continue
        a_wins = value_a > value_b if direction == "higher" else value_a < value_b
        winner, loser = (patient_a, patient_b) if a_wins else (patient_b, patient_a)
        steps.append({"criterion": criterion, "patient_a": value_a, "patient_b": value_b, "result": f"{winner['patient_id']} wins"})
        difference = round(abs(float(patient_a["priority_score"]) - float(patient_b["priority_score"])), 2)
        return {"patient_a": patient_a["patient_id"], "patient_b": patient_b["patient_id"], "near_tie": True,
                "tie_break_applied": True, "winner": winner["patient_id"], "loser": loser["patient_id"],
                "score_difference": difference, "absolute_difference": difference, "tie_break_reason": reason,
                "tie_break_rule": criterion, "tie_break_steps": steps,
                "final_order": [winner["patient_id"], loser["patient_id"]], "policy": TIE_BREAK_POLICY_NAME}
    raise RuntimeError("patient_id ordering must deterministically resolve a tie")


resolve_near_tie = resolve_tie
