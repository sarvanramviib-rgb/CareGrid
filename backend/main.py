from fastapi import FastAPI, Depends, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator
from typing import Any, List
from .scoring import rank_patients, detect_near_ties, WEIGHTS, WAIT_REFERENCE_MIN, NEAR_TIE_THRESHOLD
from .simulation import run_demo, seed_patients, SESSION
from .database import (init_db, add_event, get_events, get_patients, save_ranked_patients,
                       get_beds, get_bed, update_bed, capacity_summary,
                       add_notification, get_notifications, mark_notification_read, mark_all_notifications_read)
from .audit import audit_event
from .data_loader import dataset_summary
from .ml.model_service import (FeatureValidationError, feature_importance, predict, predict_outcome_risk,
                               status as model_status)
from .arbitration import calculate_priority_score, rank_patients as rank_arbitration_patients
from .auth import authenticate, create_session, current_user, delete_session, require_roles

DISCLAIMER = "Prototype ML estimate based on the provided ICU dataset; not a clinical diagnosis or validated clinical prediction tool."

app=FastAPI(title="CareGrid API", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
init_db()

class Patient(BaseModel):
    patient_id: str
    severity: float = Field(ge=0, le=100)
    survival_likelihood: float = Field(ge=0, le=100)
    waiting_minutes: float = Field(ge=0)
    arrival_timestamp: str

    @field_validator("survival_likelihood", mode="before")
    @classmethod
    def probability_to_percentage(cls, value):
        value = float(value)
        return value * 100 if 0 <= value <= 1 else value

class BedAction(BaseModel):
    patient_id: str | None = None

class SimulationReview(BaseModel):
    action: str
    reason: str | None = None

class ICUFeatureRecord(BaseModel):
    features: dict[str, Any]

class ICUBatchFeatureRecords(BaseModel):
    records: List[dict[str, Any]] = Field(min_length=1)

class LoginRequest(BaseModel):
    email: str
    password: str
    role: str | None = None

class ArbitrationPatient(BaseModel):
    patient_id: str
    severity: float | None = Field(default=None, ge=0, le=100)
    model_estimated_outcome_risk: float | None = Field(default=None, ge=0, le=1)
    waiting_minutes: float = Field(ge=0)
    arrival_timestamp: str
    saps_i: float | None = None
    sofa: float | None = None
    icu_features: dict[str, Any] = Field(default_factory=dict)

    def arbitration_payload(self, model_risk: float | None = None) -> dict[str, Any]:
        payload = self.model_dump()
        payload.pop("icu_features")
        payload["model_estimated_outcome_risk"] = model_risk if model_risk is not None else payload["model_estimated_outcome_risk"]
        if payload["saps_i"] is not None:
            payload["SAPS-I"] = payload.pop("saps_i")
        else:
            payload.pop("saps_i")
        if payload["sofa"] is not None:
            payload["SOFA"] = payload.pop("sofa")
        else:
            payload.pop("sofa")
        return payload


def arbitration_payload_with_model_risk(patient: ArbitrationPatient) -> dict[str, Any]:
    """Use supplied risk for backwards compatibility, otherwise invoke the trained model."""
    if patient.model_estimated_outcome_risk is not None:
        return patient.arbitration_payload()
    try:
        risk = predict_outcome_risk(patient.icu_features)["probability"]
    except (FeatureValidationError, RuntimeError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=f"Unable to derive ML outcome risk: {exc}") from exc
    return patient.arbitration_payload(risk)

@app.get("/ml/status")
@app.get("/api/ml/status")
def ml_status():
    return model_status()

@app.post("/ml/predict")
@app.post("/api/ml/predict")
def ml_predict(payload: ICUFeatureRecord):
    if not model_status().get("model_available"):
        raise HTTPException(status_code=503, detail="No trained model is available.")
    try:
        probability = predict(payload.features)
    except (FeatureValidationError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=f"Invalid ICU feature values: {exc}") from exc
    status = model_status()
    return {"model_available": True, "predicted_outcome_probability": probability,
            "model_type": status["model_type"], "target": status["target"], "disclaimer": DISCLAIMER}

@app.post("/ml/predict-batch")
@app.post("/api/ml/predict-batch")
def ml_predict_batch(payload: ICUBatchFeatureRecords):
    if not model_status().get("model_available"):
        raise HTTPException(status_code=503, detail="No trained model is available.")
    predictions = []
    for index, record in enumerate(payload.records):
        try:
            predictions.append({"index": index, "predicted_outcome_probability": predict(record)})
        except (FeatureValidationError, ValueError, TypeError) as exc:
            predictions.append({"index": index, "error": str(exc)})
    status = model_status()
    return {"model_available": True, "predictions": predictions,
            "model_type": status["model_type"], "target": status["target"], "disclaimer": DISCLAIMER}

@app.get("/ml/feature-importance")
@app.get("/api/ml/feature-importance")
def ml_feature_importance():
    if not model_status().get("model_available"):
        raise HTTPException(status_code=503, detail="No trained model is available.")
    return feature_importance()

@app.post("/arbitration/score")
@app.post("/api/arbitration/score")
def arbitration_score(patient: ArbitrationPatient, user: dict = Depends(require_roles("DOCTOR", "SUPER_ADMIN"))):
    """Score a patient transparently; this endpoint never allocates an ICU bed."""
    try:
        result = calculate_priority_score(arbitration_payload_with_model_risk(patient))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    result["near_tie"] = False
    result["allocation_notice"] = "ML-assisted prototype decision support only; final allocation remains with the treating clinician."
    return result

@app.post("/arbitration/rank")
@app.post("/api/arbitration/rank")
def arbitration_rank(patients: List[ArbitrationPatient], user: dict = Depends(require_roles("DOCTOR", "SUPER_ADMIN"))):
    if not patients:
        raise HTTPException(status_code=422, detail="At least one patient is required.")
    try:
        prepared = [arbitration_payload_with_model_risk(patient) for patient in patients]
        result = rank_arbitration_patients(prepared)
        add_event(audit_event("QUEUE_RECALCULATED", "ML-assisted priority queue recalculated.",
                              {"patient_count": len(result["patients"]), "patients": [
                                  {"patient_id": row["patient_id"], "priority_score": row["priority_score"],
                                   "ml_outcome_risk": row["ml_outcome_risk"]} for row in result["patients"]]},
                              reason="Trained outcome-risk signal applied within the prototype policy"))
        for tie in result["near_ties"]:
            add_event(audit_event("NEAR_TIE_DETECTED", f"Near-tie detected between {tie['patient_a']} and {tie['patient_b']}.",
                                  {"patient_a": tie["patient_a"], "patient_b": tie["patient_b"], "score_difference": tie["score_difference"]}, reason="Scores differ by less than 1.0"))
            add_event(audit_event("TIE_BREAK_APPLIED", f"{tie['winner']} ranked above {tie['loser']}.", tie,
                                  patient_id=tie["winner"], reason=tie["tie_break_reason"]))
            notify_staff("NEAR_TIE", "Near-tie requires review",
                         f"{tie['patient_a']} and {tie['patient_b']} are within {tie['score_difference']} points; "
                         f"tie-break applied: {tie['tie_break_reason']}.", roles=["DOCTOR", "SUPER_ADMIN"])
        return result
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


STAFF_ROLES = ["DOCTOR", "NURSE", "ATTENDER", "SUPER_ADMIN"]


def notify_staff(type, title, message, roles=None):
    return add_notification(type, title, message, roles=roles or STAFF_ROLES)


def notify_patient(patient_id, type, title, message):
    return add_notification(type, title, message, patient_id=patient_id)


def record_rank_changes(previous, ranked, reason="Queue recalculated"):
    previous_ranks = {row["patient_id"]: row["rank"] for row in previous}
    for row in ranked:
        old_rank = previous_ranks.get(row["patient_id"])
        if old_rank is not None and old_rank != row["rank"]:
            add_event(audit_event("PATIENT_RANK_CHANGED", f"{row['patient_id']} moved from rank {old_rank} to {row['rank']}.",
                                  patient_id=row["patient_id"], previous_state={"rank": old_rank},
                                  new_state={"rank": row["rank"]}, reason=reason))
            if row["rank"] < old_rank:
                notify_staff("RANK_CHANGED", "Priority queue updated",
                             f"{row['patient_id']} moved up to rank #{row['rank']} (from #{old_rank}).",
                             roles=["DOCTOR", "NURSE", "SUPER_ADMIN"])
            notify_patient(row["patient_id"], "RANK_CHANGED", "Your queue position changed",
                           f"Your position in the ICU priority queue is now #{row['rank']}.")


def ranked_queue():
    stored = get_patients()
    if not stored:
        stored = rank_patients(seed_patients())
    ranked = rank_patients(stored)
    save_ranked_patients(ranked)
    return ranked

@app.get("/api/health")
def health(): return {"status":"ok","service":"CareGrid"}

@app.post("/auth/login")
@app.post("/api/auth/login")
def login(payload: LoginRequest):
    user = authenticate(payload.email, payload.password, payload.role)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid demo credentials or selected role")
    token = create_session(user)
    return {"access_token": token, "token_type": "bearer", "user": user,
            "disclaimer": "CareGrid is a hackathon prototype using synthetic/de-identified data. It is not a clinical system."}

@app.post("/auth/logout")
@app.post("/api/auth/logout")
def logout(user: dict = Depends(current_user), authorization: str | None = Header(default=None)):
    # The frontend supplies the bearer token explicitly; invalidating the active
    # session is the only state change required for this in-memory demo layer.
    delete_session(authorization.split(" ", 1)[1].strip() if authorization and authorization.lower().startswith("bearer ") else None)
    return {"logged_out": True}

@app.get("/auth/me")
@app.get("/api/auth/me")
def me(user: dict = Depends(current_user)):
    return {"user": user}

@app.get("/notifications")
@app.get("/api/notifications")
def notifications(unread_only: bool = Query(False), limit: int = Query(50, ge=1, le=200), user: dict = Depends(current_user)):
    items = get_notifications(role=user["role"], user_id=user.get("user_id"), patient_id=user.get("patient_id"),
                              unread_only=unread_only, limit=limit)
    unread_count = len(get_notifications(role=user["role"], user_id=user.get("user_id"), patient_id=user.get("patient_id"),
                                         unread_only=True, limit=200))
    return {"notifications": items, "unread_count": unread_count}


@app.post("/notifications/{notification_id}/read")
@app.post("/api/notifications/{notification_id}/read")
def read_notification(notification_id: int, user: dict = Depends(current_user)):
    if not mark_notification_read(notification_id):
        raise HTTPException(status_code=404, detail="Notification not found")
    return {"marked_read": True}


@app.post("/notifications/read-all")
@app.post("/api/notifications/read-all")
def read_all_notifications(user: dict = Depends(current_user)):
    count = mark_all_notifications_read(role=user["role"], user_id=user.get("user_id"), patient_id=user.get("patient_id"))
    return {"marked_read": count}


@app.get("/admin/overview")
@app.get("/api/admin/overview")
def admin_overview(user: dict = Depends(require_roles("SUPER_ADMIN"))):
    return {"role": user["role"], "users": 5, "beds": capacity_summary(), "model": model_status(), "audit_events": len(get_events())}

@app.get("/api/demo/arbitration-patients")
def demo_arbitration_patients():
    """Provide fixed, de-identified model-input scenarios for the UI demonstration."""
    return {"patients": [{key: patient[key] for key in ("patient_id", "severity", "waiting_minutes", "arrival_timestamp", "icu_features")}
                         for patient in seed_patients()[:3]],
            "provenance": "Supplied de-identified ICU feature records used for synthetic demo scenarios; outcome labels are not returned or used."}

@app.get("/api/data/summary")
@app.get("/data/summary")
def data_summary():
    return dataset_summary()

@app.get("/api/policy")
def policy():
    return {"weights":WEIGHTS,"wait_reference_minutes":WAIT_REFERENCE_MIN,"near_tie_threshold":NEAR_TIE_THRESHOLD,"disclaimer":"Prototype policy weights only; not medically validated."}

@app.get("/api/patients")
def patients(user: dict = Depends(require_roles("DOCTOR", "NURSE", "ATTENDER", "SUPER_ADMIN"))):
    ranked = ranked_queue()
    return {"patients": ranked, "near_ties": detect_near_ties(ranked), "near_tie_threshold": NEAR_TIE_THRESHOLD}

@app.get("/api/patients/{patient_id}/explanation")
def patient_explanation(patient_id: str, user: dict = Depends(require_roles("DOCTOR", "NURSE", "ATTENDER", "SUPER_ADMIN", "PATIENT"))):
    if user["role"] == "PATIENT" and user.get("patient_id") != patient_id:
        raise HTTPException(status_code=403, detail="Patients may access only their own care information")
    ranked = ranked_queue()
    near_ties = detect_near_ties(ranked)
    patient = next((row for row in ranked if row["patient_id"] == patient_id), None)
    if patient is None:
        raise HTTPException(status_code=404, detail="Patient not found")
    contributions = patient["contributions"]
    waiting_normalized = round(min(patient["waiting_minutes"] / WAIT_REFERENCE_MIN, 1) * 100, 2)
    tie_record = next((record for record in near_ties if patient_id in (record["patient_a"], record["patient_b"])), None)
    return {
        "patient": patient,
        "explanation": {
            "priority_score": patient["priority_score"],
            "clinical_factors": {
                "severity": patient["severity"],
                "survival_likelihood": patient["survival_likelihood"],
                "waiting_minutes": patient["waiting_minutes"],
            },
            "normalization": {
                "severity_normalized": patient["severity"],
                "survival_normalized": patient["survival_likelihood"],
                "waiting_normalized": waiting_normalized,
                "waiting_reference_minutes": WAIT_REFERENCE_MIN,
            },
            "contributions": contributions,
            "decision_status": {
                "tie_break_required": tie_record is not None,
                "tie_break_applied": tie_record is not None,
                "tie_break": tie_record["tie_break_reason"] if tie_record else "Not required",
                "tie_break_rule": tie_record["tie_break_rule"] if tie_record else None,
                "current_rank": patient["rank"],
                "policy_version": "CareGrid prototype policy v1.0",
                "weights": WEIGHTS,
            },
            "near_ties": [record for record in near_ties if patient_id in (record["patient_a"], record["patient_b"])],
        },
    }

@app.post("/api/rank")
def rank(items: List[Patient]):
    ranked=rank_patients([p.model_dump() for p in items])
    event=audit_event("QUEUE_RECALCULATED", "Priority queue recalculated using configured prototype policy.", {"patient_count":len(items)})
    add_event(event)
    return {"ranked":ranked,"near_ties":detect_near_ties(ranked),"near_tie_threshold":NEAR_TIE_THRESHOLD,"audit_event":event}

@app.post("/api/patients", status_code=201)
def create_patient(patient: Patient):
    existing = get_patients()
    if any(row["patient_id"] == patient.patient_id for row in existing):
        raise HTTPException(status_code=409, detail="Patient already exists; use PUT to update")
    ranked = rank_patients([*existing, patient.model_dump()])
    record_rank_changes(existing, ranked, "Queue recalculated after patient added")
    save_ranked_patients(ranked)
    add_event(audit_event("PATIENT_ADDED", f"{patient.patient_id} entered the ICU queue.", patient.model_dump(),
                          patient_id=patient.patient_id, new_state={"rank": next(x["rank"] for x in ranked if x["patient_id"] == patient.patient_id)}, reason="Simulation or clinician queue update"))
    notify_staff("PATIENT_ADDED", "New patient in queue", f"{patient.patient_id} entered the ICU priority queue.")
    return {"patients": ranked}

@app.put("/api/patients/{patient_id}")
def update_patient(patient_id: str, patient: Patient):
    if patient.patient_id != patient_id:
        raise HTTPException(status_code=400, detail="patient_id must match the URL")
    existing = get_patients()
    if not any(row["patient_id"] == patient_id for row in existing):
        raise HTTPException(status_code=404, detail="Patient not found")
    previous = next(row for row in existing if row["patient_id"] == patient_id)
    ranked = rank_patients([p.model_dump() if row["patient_id"] == patient_id else row for row in existing])
    record_rank_changes(existing, ranked, "Queue recalculated after patient updated")
    save_ranked_patients(ranked)
    add_event(audit_event("PATIENT_UPDATED", f"{patient_id} was updated.", patient.model_dump(), patient_id=patient_id,
                          previous_state=previous, new_state=patient.model_dump(), reason="Clinician queue update"))
    return {"patients": ranked}

@app.get("/api/audit")
def audit(user: dict = Depends(require_roles("DOCTOR", "NURSE", "ATTENDER", "SUPER_ADMIN"))): return {"events":get_events()}

@app.get("/audit/events")
@app.get("/api/audit/events")
def audit_events(limit: int = Query(50, ge=1, le=200), user: dict = Depends(require_roles("DOCTOR", "NURSE", "ATTENDER", "SUPER_ADMIN"))):
    return {"events": get_events(limit), "limit": limit}

@app.get("/audit/patient/{patient_id}")
@app.get("/api/audit/patient/{patient_id}")
def patient_audit_events(patient_id: str, limit: int = Query(50, ge=1, le=200), user: dict = Depends(require_roles("DOCTOR", "NURSE", "ATTENDER", "SUPER_ADMIN"))):
    return {"patient_id": patient_id, "events": get_events(limit, patient_id)}

@app.post("/api/audit")
def audit_custom(payload: dict, user: dict = Depends(require_roles("DOCTOR", "NURSE", "ATTENDER", "SUPER_ADMIN"))):
    event=audit_event(payload.get("event_type","MANUAL"),payload.get("message","Event recorded"),payload.get("details",{}))
    add_event(event); return event

@app.post("/api/simulation/run")
def simulation(user: dict = Depends(require_roles("DOCTOR", "SUPER_ADMIN"))):
    result=run_demo()
    event=audit_event("SIMULATION_RUN","Synthetic multi-patient arbitration scenario executed.",{"patients":len(result["patients"]),"beds":result["beds"]})
    add_event(event); result["audit_event"]=event; return result


def simulation_response():
    return SESSION.snapshot(capacity_summary())


@app.post("/api/simulation/start")
def simulation_start(user: dict = Depends(require_roles("DOCTOR", "SUPER_ADMIN"))):
    SESSION.reset()
    SESSION.initial_beds = get_beds()
    SESSION.status = "RUNNING"
    event = SESSION.event("SIMULATION_STARTED", "Synthetic ICU arbitration simulation started.")
    add_event(audit_event(event["event_type"], event["description"], reason="Interactive demo started"))
    return simulation_response()


@app.post("/api/simulation/pause")
def simulation_pause(user: dict = Depends(require_roles("DOCTOR", "SUPER_ADMIN"))):
    SESSION.status = "PAUSED" if SESSION.status == "RUNNING" else "RUNNING"
    return simulation_response()


@app.post("/api/simulation/next")
def simulation_next(user: dict = Depends(require_roles("DOCTOR", "SUPER_ADMIN"))):
    if SESSION.status == "READY":
        simulation_start()
    if SESSION.status == "PAUSED":
        raise HTTPException(status_code=409, detail="Resume the simulation before advancing.")
    demo = seed_patients()
    if SESSION.cursor < len(demo):
        patient = demo[SESSION.cursor]; SESSION.active.append(patient); SESSION.cursor += 1
        event = SESSION.event("PATIENT_ARRIVED", f"{patient['patient_id']} entered the priority queue.", patient["patient_id"])
        add_event(audit_event(event["event_type"], event["description"], patient_id=patient["patient_id"], new_state={"queue_size": len(SESSION.active)}, reason="Synthetic demo arrival"))
        ranked = SESSION.ranking()
        add_event(audit_event("QUEUE_RECALCULATED", "Priority queue recalculated after patient arrival.", {"patient_count": len(SESSION.active)}, reason="Synthetic demo arrival"))
        notify_staff("PATIENT_ADDED", "New patient in simulation queue", f"{patient['patient_id']} entered the ICU priority queue.")
        for tie in ranked["near_ties"]:
            add_event(audit_event("NEAR_TIE_DETECTED", f"Near-tie detected between {tie['patient_a']} and {tie['patient_b']}.", tie, reason="Scores differ by less than 1.0"))
            add_event(audit_event("TIE_BREAK_APPLIED", f"{tie['winner']} ranked above {tie['loser']}.", tie, patient_id=tie["winner"], reason=tie["tie_break_reason"]))
            notify_staff("NEAR_TIE", "Near-tie requires review",
                         f"{tie['patient_a']} and {tie['patient_b']} are within threshold; tie-break applied: {tie['tie_break_reason']}.",
                         roles=["DOCTOR", "SUPER_ADMIN"])
    elif SESSION.cursor == len(demo):
        bed = next((item for item in get_beds() if item["status"] == "OCCUPIED"), None)
        if bed:
            update_bed(bed["bed_id"], "AVAILABLE")
            event = SESSION.event("BED_RELEASED", f"{bed['bed_id']} became available.", bed_id=bed["bed_id"])
            add_event(audit_event("BED_RELEASED", event["description"], {"bed_id": bed["bed_id"]}, previous_state=bed, new_state=get_bed(bed["bed_id"]), reason="Synthetic ICU discharge"))
        SESSION.cursor += 1
        SESSION.event("QUEUE_RECALCULATED", "Priority queue recalculated after ICU capacity changed.")
    else:
        SESSION.status = "COMPLETE"
    return simulation_response()


@app.post("/api/simulation/review")
def simulation_review(review: SimulationReview, user: dict = Depends(require_roles("DOCTOR", "SUPER_ADMIN"))):
    snapshot = simulation_response(); patient_id = snapshot["recommended_patient_id"]
    if not patient_id:
        raise HTTPException(status_code=409, detail="No recommendation is available for review.")
    action = review.action.lower()
    if action not in ("accept", "override"):
        raise HTTPException(status_code=422, detail="action must be accept or override")
    event_type = "ALLOCATION_ACCEPTED" if action == "accept" else "ALLOCATION_OVERRIDDEN"
    if action == "accept":
        bed = next((item for item in get_beds() if item["status"] == "AVAILABLE"), None)
        if not bed: raise HTTPException(status_code=409, detail="No ICU bed is available.")
        update_bed(bed["bed_id"], "OCCUPIED", patient_id); SESSION.recommendations += 1
    else: SESSION.overrides += 1
    verb = "accepted" if action == "accept" else "overrode"
    description = f"Clinician {verb} the recommendation for {patient_id}."
    SESSION.event("CLINICIAN_REVIEWED", description, patient_id)
    add_event(audit_event("CLINICIAN_REVIEWED", description, patient_id=patient_id, reason=review.reason or "Clinician review"))
    add_event(audit_event(event_type, description, patient_id=patient_id, reason=review.reason or "Clinician review"))
    return simulation_response()


@app.post("/api/simulation/reset")
def simulation_reset(user: dict = Depends(require_roles("DOCTOR", "SUPER_ADMIN"))):
    for bed in SESSION.initial_beds or []:
        update_bed(bed["bed_id"], bed["status"], bed["patient_id"])
    SESSION.reset(); SESSION.event("SIMULATION_RESET", "Simulation reset to its initial state.")
    add_event(audit_event("SIMULATION_RESET", "Simulation reset to its initial state.", reason="Interactive demo reset"))
    return simulation_response()

def bed_response(bed, event=None, queue_refreshed=False):
    return {
        "bed": bed,
        "capacity": capacity_summary(),
        "audit_event": event,
        "queue_refreshed": queue_refreshed,
        "allocation_notice": "Bed availability does not automatically constitute allocation.",
    }


def require_bed(bed_id):
    bed = get_bed(bed_id)
    if not bed:
        raise HTTPException(status_code=404, detail="ICU bed not found")
    return bed


@app.get("/api/beds")
def beds(user: dict = Depends(require_roles("DOCTOR", "NURSE", "ATTENDER", "SUPER_ADMIN"))):
    return {"beds": get_beds(), "capacity": capacity_summary(),
            "allocation_notice": "Bed availability does not automatically constitute allocation."}


@app.post("/api/beds/{bed_id}/occupy")
def occupy_bed(bed_id: str, action: BedAction, user: dict = Depends(require_roles("ATTENDER", "SUPER_ADMIN"))):
    bed = require_bed(bed_id)
    if bed["status"] not in ("AVAILABLE", "RESERVED"):
        raise HTTPException(status_code=409, detail=f"{bed_id} cannot be occupied while {bed['status']}")
    if not action.patient_id:
        raise HTTPException(status_code=422, detail="patient_id is required to occupy a bed")
    updated = update_bed(bed_id, "OCCUPIED", action.patient_id)
    event = audit_event("BED_OCCUPIED", f"{bed_id} occupied by {action.patient_id}.", {"bed_id": bed_id, "patient_id": action.patient_id})
    add_event(event)
    return bed_response(updated, event)


@app.post("/api/beds/{bed_id}/release")
def release_bed(bed_id: str, user: dict = Depends(require_roles("NURSE", "ATTENDER", "SUPER_ADMIN"))):
    bed = require_bed(bed_id)
    if bed["status"] not in ("OCCUPIED", "RESERVED"):
        raise HTTPException(status_code=409, detail=f"{bed_id} is not occupied or reserved")
    previous_patient = bed["patient_id"]
    updated = update_bed(bed_id, "AVAILABLE")
    event = audit_event("BED_AVAILABLE", f"{bed_id} became available; priority queue refreshed.", {"bed_id": bed_id, "previous_patient_id": previous_patient})
    add_event(event)
    ranked_queue()  # Recalculate recommendations only; never allocate a patient automatically.
    refresh_event = audit_event("QUEUE_RECALCULATED", "Priority queue refreshed after ICU bed availability changed.", {"bed_id": bed_id, "patient_count": len(get_patients())})
    add_event(refresh_event)
    notify_staff("BED_AVAILABLE", "ICU bed available", f"{bed_id} is now available; the priority queue has been refreshed.",
                 roles=["ATTENDER", "NURSE", "DOCTOR", "SUPER_ADMIN"])
    return bed_response(updated, event, queue_refreshed=True)


@app.post("/api/beds/{bed_id}/reserve")
def reserve_bed(bed_id: str, action: BedAction, user: dict = Depends(require_roles("ATTENDER", "SUPER_ADMIN"))):
    bed = require_bed(bed_id)
    if bed["status"] != "AVAILABLE":
        raise HTTPException(status_code=409, detail=f"{bed_id} cannot be reserved while {bed['status']}")
    updated = update_bed(bed_id, "RESERVED", action.patient_id)
    event = audit_event("BED_RESERVED", f"{bed_id} reserved by clinician control.", {"bed_id": bed_id, "patient_id": action.patient_id})
    add_event(event)
    return bed_response(updated, event)


@app.post("/api/beds/{bed_id}/unavailable")
def mark_bed_unavailable(bed_id: str, user: dict = Depends(require_roles("ATTENDER", "SUPER_ADMIN"))):
    bed = require_bed(bed_id)
    if bed["status"] == "OCCUPIED":
        raise HTTPException(status_code=409, detail="Release an occupied bed before marking it unavailable")
    updated = update_bed(bed_id, "UNAVAILABLE")
    event = audit_event("BED_UNAVAILABLE", f"{bed_id} marked unavailable.", {"bed_id": bed_id})
    add_event(event)
    return bed_response(updated, event)
