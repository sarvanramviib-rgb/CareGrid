from datetime import datetime, timezone
from uuid import uuid4


def audit_event(event_type: str, description: str, details=None, *, patient_id=None, previous_state=None, new_state=None, reason=None):
    details = details or {}
    return {"event_id": str(uuid4()), "timestamp": datetime.now(timezone.utc).isoformat(), "event_type": event_type,
            "patient_id": patient_id or details.get("patient_id"), "description": description, "message": description,
            "previous_state": previous_state or {}, "new_state": new_state or {}, "reason": reason or "", "details": details}
