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
        con.execute("""CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
            roles TEXT, user_id TEXT, patient_id TEXT,
            type TEXT NOT NULL, title TEXT NOT NULL, message TEXT NOT NULL,
            read INTEGER NOT NULL DEFAULT 0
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


def add_notification(type, title, message, roles=None, user_id=None, patient_id=None):
    """Create a notification. Target it with `roles` (list of role names), a specific
    `user_id`, or a `patient_id` (delivered to that patient plus staff with queue access).
    Leaving all three unset broadcasts to every authenticated user."""
    created_at = datetime.now(timezone.utc).isoformat()
    roles_csv = ",".join(roles) if roles else None
    with sqlite3.connect(DB_PATH) as con:
        cursor = con.execute(
            "INSERT INTO notifications(created_at, roles, user_id, patient_id, type, title, message, read) "
            "VALUES (?,?,?,?,?,?,?,0)",
            (created_at, roles_csv, user_id, patient_id, type, title, message),
        )
    return {
        "id": cursor.lastrowid, "created_at": created_at, "roles": roles or [], "user_id": user_id,
        "patient_id": patient_id, "type": type, "title": title, "message": message, "read": False,
    }


def _notification_row(row):
    keys = ("id", "created_at", "roles", "user_id", "patient_id", "type", "title", "message", "read")
    record = dict(zip(keys, row))
    record["roles"] = record["roles"].split(",") if record["roles"] else []
    record["read"] = bool(record["read"])
    return record


def get_notifications(role=None, user_id=None, patient_id=None, unread_only=False, limit=50):
    """Return notifications visible to a user: broadcasts (no targeting), notifications
    aimed at their role, their user_id, or (for patients) their patient_id."""
    clauses = ["(roles IS NULL AND user_id IS NULL AND patient_id IS NULL)"]
    params = []
    if role:
        clauses.append("roles LIKE ?")
        params.append(f"%{role}%")
    if user_id:
        clauses.append("user_id = ?")
        params.append(user_id)
    if patient_id:
        clauses.append("patient_id = ?")
        params.append(patient_id)
    query = f"SELECT id, created_at, roles, user_id, patient_id, type, title, message, read FROM notifications WHERE ({' OR '.join(clauses)})"
    if unread_only:
        query += " AND read = 0"
    query += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with sqlite3.connect(DB_PATH) as con:
        rows = con.execute(query, params).fetchall()
    return [_notification_row(row) for row in rows]


def mark_notification_read(notification_id):
    with sqlite3.connect(DB_PATH) as con:
        cursor = con.execute("UPDATE notifications SET read = 1 WHERE id = ?", (notification_id,))
        changed = cursor.rowcount
    return changed > 0


def mark_all_notifications_read(role=None, user_id=None, patient_id=None):
    clauses = ["(roles IS NULL AND user_id IS NULL AND patient_id IS NULL)"]
    params = []
    if role:
        clauses.append("roles LIKE ?")
        params.append(f"%{role}%")
    if user_id:
        clauses.append("user_id = ?")
        params.append(user_id)
    if patient_id:
        clauses.append("patient_id = ?")
        params.append(patient_id)
    query = f"UPDATE notifications SET read = 1 WHERE ({' OR '.join(clauses)}) AND read = 0"
    with sqlite3.connect(DB_PATH) as con:
        cursor = con.execute(query, params)
        return cursor.rowcount


def capacity_summary():
    beds = get_beds()
    counts = {status: 0 for status in ("AVAILABLE", "OCCUPIED", "RESERVED", "UNAVAILABLE")}
    for bed in beds:
        counts[bed["status"]] += 1
    return {"total": len(beds), **{key.lower(): value for key, value in counts.items()}}
