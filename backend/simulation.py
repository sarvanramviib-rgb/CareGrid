"""Stateful synthetic ICU demonstration; it never autonomously allocates a bed."""
from datetime import datetime, timedelta, timezone
from .arbitration import rank_patients
from .data_loader import load_icu_data
from .ml.model_service import predict_outcome_risk

BASE = datetime(2026, 8, 17, 14, 0, 0, tzinfo=timezone.utc)

DEMO_SCENARIOS = [
    # These are fixed demo scenarios. Clinical feature inputs come from supplied
    # de-identified ICU feature rows; the observed outcome column is never read.
    ("CG-DEMO-001", 147129, 95, 42), ("CG-DEMO-002", 150542, 88, 61),
    ("CG-DEMO-003", 133611, 90, 42), ("CG-DEMO-004", 145285, 72, 93),
    # CG-DEMO-003 and CG-DEMO-005 remain a deliberate near-tie resolved by severity.
    ("CG-DEMO-005", 136749, 84, 42), ("CG-DEMO-006", 137136, 81, 24),
]


def seed_patients():
    features = load_icu_data()["features"].set_index("recordid")
    patients = []
    for patient_id, record_id, severity, waiting in DEMO_SCENARIOS:
        if record_id not in features.index:
            raise RuntimeError(f"Configured ICU demo record {record_id} is unavailable.")
        icu_features = features.loc[record_id].dropna().to_dict()
        risk = predict_outcome_risk(icu_features)["probability"]
        patients.append({
            "patient_id": patient_id, "severity": severity,
            "model_estimated_outcome_risk": risk, "icu_features": icu_features,
            "data_provenance": "Supplied de-identified ICU feature record used for a synthetic demo scenario; outcome label not used.",
            "waiting_minutes": waiting,
            "arrival_timestamp": (BASE - timedelta(minutes=waiting)).isoformat(),
        })
    return patients

class SimulationSession:
    def reset(self): self.status,self.cursor,self.active,self.events,self.initial_beds,self.recommendations,self.overrides="READY",0,[],[],None,0,0
    def __init__(self): self.reset()
    def event(self,event_type,description,patient_id=None,bed_id=None):
        event={"timestamp":(BASE+timedelta(seconds=len(self.events)*20)).isoformat(),"event_type":event_type,"description":description,"patient_id":patient_id,"bed_id":bed_id};self.events.append(event);return event
    def ranking(self): return rank_patients(self.active) if self.active else {"patients":[],"near_ties":[],"near_ties_detected":0,"tie_breaks_applied":0}
    def snapshot(self,capacity):
        ranking=self.ranking()
        return {"status":self.status,"simulation_time":(BASE+timedelta(seconds=len(self.events)*20)).isoformat(),"patients":ranking["patients"],"near_ties":ranking["near_ties"],"capacity":capacity,"events":self.events,"cursor":self.cursor,"total_events":len(seed_patients())+1,"recommended_patient_id":ranking["patients"][0]["patient_id"] if ranking["patients"] and capacity.get("available",0) else None,"summary":{"patients_processed":len(self.active),"recommendations":self.recommendations,"near_ties":ranking["near_ties_detected"],"tie_breaks":ranking["tie_breaks_applied"],"clinician_overrides":self.overrides,"audit_events":len(self.events)}}

SESSION=SimulationSession()

def run_demo():
    patients=seed_patients(); ranked=rank_patients(patients)
    return {"patients":patients,"ranked":ranked["patients"],"beds":3,"events":[{"time":f"14:0{i}:00","event":f"{p['patient_id']} queued","patient":p["patient_id"]} for i,p in enumerate(patients)]}
