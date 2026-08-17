import sqlite3
import json
from pathlib import Path
from datetime import datetime, timezone

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "caregrid.db"
DB_PATH.parent.mkdir(exist_ok=True)

def init_db():
    with sqlite3.connect(DB_PATH) as con:
        con.execute("CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT, event_type TEXT, message TEXT, details TEXT)")
        con.execute("""CREATE TABLE IF NOT EXISTS patients (
            patient_id TEXT PRIMARY KEY, severity REAL NOT NULL,
            survival_likelihood REAL NOT NULL, waiting_minutes REAL NOT NULL,
            arrival_timestamp TEXT NOT NULL, priority_score REAL NOT NULL DEFAULT 0,
            rank INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'Normal'
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS icu_beds (
            bed_id TEXT PRIMARY KEY,
            status TEXT NOT NULL CHECK(status IN ('AVAILABLE', 'OCCUPIED', 'RESERVED', 'UNAVAILABLE')),
            patient_id TEXT,
            updated_at TEXT NOT NULL
        )""")
        # A small, realistic default unit for the demo. Existing data is never overwritten.
        if con.execute("SELECT COUNT(*) FROM icu_beds").fetchone()[0] == 0:
            now = datetime.now(timezone.utc).isoformat()
            beds = [
                *[(f"ICU-{number:02d}", "OCCUPIED", f"INPATIENT-{number:02d}", now) for number in range(1, 9)],
                *[(f"ICU-{number:02d}", "AVAILABLE", None, now) for number in range(9, 12)],
                ("ICU-12", "UNAVAILABLE", None, now),
            ]
            con.executemany("INSERT INTO icu_beds(bed_id, status, patient_id, updated_at) VALUES(?,?,?,?)", beds)


def save_ranked_patients(patients):
    with sqlite3.connect(DB_PATH) as con:
        con.executemany("""INSERT INTO patients
            (patient_id, severity, survival_likelihood, waiting_minutes, arrival_timestamp, priority_score, rank, status)
            VALUES (:patient_id, :severity, :survival_likelihood, :waiting_minutes, :arrival_timestamp, :priority_score, :rank, :status)
            ON CONFLICT(patient_id) DO UPDATE SET severity=excluded.severity,
              survival_likelihood=excluded.survival_likelihood, waiting_minutes=excluded.waiting_minutes,
              arrival_timestamp=excluded.arrival_timestamp, priority_score=excluded.priority_score,
              rank=excluded.rank, status=excluded.status
        """, patients)


def get_patients():
    with sqlite3.connect(DB_PATH) as con:
        rows = con.execute("""SELECT patient_id, severity, survival_likelihood, waiting_minutes,
            arrival_timestamp, priority_score, rank, status FROM patients ORDER BY rank, patient_id""").fetchall()
    keys = ("patient_id", "severity", "survival_likelihood", "waiting_minutes", "arrival_timestamp", "priority_score", "rank", "status")
    return [dict(zip(keys, row)) for row in rows]

def add_event(event):
    with sqlite3.connect(DB_PATH) as con:
        con.execute("INSERT INTO audit(timestamp,event_type,message,details) VALUES(?,?,?,?)", (event["timestamp"], event["event_type"], event.get("description", event.get("message", "Event recorded")), json.dumps(event)))

def get_events(limit=50, patient_id=None):
    with sqlite3.connect(DB_PATH) as con:
        rows = con.execute("SELECT timestamp,event_type,message,details FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    events = []
    for timestamp, event_type, message, details in rows:
        payload = json.loads(details)
        if "event_id" not in payload:
            payload = {"event_id": f"legacy-{timestamp}", "timestamp": timestamp, "event_type": event_type,
                       "patient_id": payload.get("patient_id"), "description": message, "message": message,
                       "previous_state": {}, "new_state": {}, "reason": "", "details": payload}
        if patient_id is None or payload.get("patient_id") == patient_id:
            events.append(payload)
    return events


def get_beds():
    with sqlite3.connect(DB_PATH) as con:
        rows = con.execute("SELECT bed_id, status, patient_id, updated_at FROM icu_beds ORDER BY bed_id").fetchall()
    return [dict(zip(("bed_id", "status", "patient_id", "updated_at"), row)) for row in rows]


def get_bed(bed_id):
    with sqlite3.connect(DB_PATH) as con:
        row = con.execute("SELECT bed_id, status, patient_id, updated_at FROM icu_beds WHERE bed_id=?", (bed_id,)).fetchone()
    return dict(zip(("bed_id", "status", "patient_id", "updated_at"), row)) if row else None


def update_bed(bed_id, status, patient_id=None):
    updated_at = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(DB_PATH) as con:
        cursor = con.execute(
            "UPDATE icu_beds SET status=?, patient_id=?, updated_at=? WHERE bed_id=?",
            (status, patient_id, updated_at, bed_id),
        )
        changed = cursor.rowcount
    if changed == 0:
        return None
    return get_bed(bed_id)


def capacity_summary():
    beds = get_beds()
    counts = {status: 0 for status in ("AVAILABLE", "OCCUPIED", "RESERVED", "UNAVAILABLE")}
    for bed in beds:
        counts[bed["status"]] += 1
    return {"total": len(beds), **{key.lower(): value for key, value in counts.items()}}
