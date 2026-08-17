"""Small hackathon-safe authentication and role authorization layer."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from typing import Callable

from fastapi import Depends, Header, HTTPException, status

ROLES = {"DOCTOR", "NURSE", "PATIENT", "ATTENDER", "SUPER_ADMIN"}
DEMO_PASSWORD_HASH = "hitnX6vLjn5a2EjLqve1tqKih4uSQCEqT8RB4uF/vYc="
DEMO_SALT = b"caregrid-demo-salt"

DEMO_USERS = {
    "doctor@caregrid.demo": {"user_id": "demo-doctor", "display_name": "Dr. Demo User", "role": "DOCTOR"},
    "nurse@caregrid.demo": {"user_id": "demo-nurse", "display_name": "Nurse Demo User", "role": "NURSE"},
    "patient@caregrid.demo": {"user_id": "CG-DEMO-001", "display_name": "Demo Patient", "role": "PATIENT", "patient_id": "CG-DEMO-001"},
    "attender@caregrid.demo": {"user_id": "demo-attender", "display_name": "Attender Demo User", "role": "ATTENDER"},
    "admin@caregrid.demo": {"user_id": "demo-admin", "display_name": "Super Admin Demo User", "role": "SUPER_ADMIN"},
}
_sessions: dict[str, dict] = {}


def normalize_role(role: str) -> str:
    normalized = str(role).strip().upper().replace("-", "_")
    if normalized not in ROLES:
        raise ValueError(f"Unsupported role: {role}")
    return normalized


def _password_digest(password: str) -> str:
    return base64.b64encode(hashlib.pbkdf2_hmac("sha256", password.encode(), DEMO_SALT, 120_000)).decode()


def authenticate(email: str, password: str, requested_role: str | None = None) -> dict | None:
    user = DEMO_USERS.get(email.strip().lower())
    if not user or not hmac.compare_digest(_password_digest(password), DEMO_PASSWORD_HASH):
        return None
    if requested_role and normalize_role(requested_role) != user["role"]:
        return None
    return dict(user)


def create_session(user: dict) -> str:
    token = secrets.token_urlsafe(32)
    _sessions[token] = dict(user)
    return token


def get_session(token: str | None) -> dict | None:
    return _sessions.get(token or "")


def delete_session(token: str | None) -> None:
    if token:
        _sessions.pop(token, None)


def current_user(authorization: str | None = Header(default=None)) -> dict:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    user = get_session(authorization.split(" ", 1)[1].strip())
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session")
    return user


def require_roles(*roles: str) -> Callable:
    allowed = {normalize_role(role) for role in roles}

    def dependency(user: dict = Depends(current_user)) -> dict:
        if user["role"] not in allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access restricted")
        return user

    return dependency
