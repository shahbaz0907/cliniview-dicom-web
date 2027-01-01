from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from fastapi import Depends, HTTPException, Request, status

from app import database as db

ALL_SCREENS = ["worklist", "viewer", "network", "logs", "admin"]
ALL_RIGHTS = ["read", "create", "write", "delete"]

SESSION_COOKIE_NAME = "logiq_session"
SESSION_TTL_HOURS = 24
PBKDF2_ITERATIONS = 310_000


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, iter_str, salt_hex, hash_hex = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(dk, expected)
    except Exception:
        return False


def expected_superadmin_password() -> str:
    """Dynamic daily superadmin password in format $ihdc@ddmmyy."""
    return f"$ihdc@{datetime.now().strftime('%d%m%y')}"


def verify_superadmin_password(password: str) -> bool:
    return hmac.compare_digest(password, expected_superadmin_password())


def ensure_default_admin() -> None:
    existing = db.get_user_by_username("admin")
    if existing is None:
        db.create_user(
            username="admin",
            full_name="System Administrator",
            password_hash=hash_password("$ihdc@786"),
            screens=ALL_SCREENS,
            rights=ALL_RIGHTS,
            is_admin=True,
            is_active=True,
        )
    super_existing = db.get_user_by_username("superadmin")
    if super_existing is None:
        db.create_user(
            username="superadmin",
            full_name="Super Administrator",
            password_hash=hash_password(expected_superadmin_password()),
            screens=ALL_SCREENS,
            rights=ALL_RIGHTS,
            is_admin=True,
            is_active=True,
        )


def create_user_session(user_id: int, ip_address: str) -> str:
    token = secrets.token_urlsafe(32)
    expires_at = (datetime.now(timezone.utc) + timedelta(hours=SESSION_TTL_HOURS)).isoformat(
        timespec="seconds"
    )
    db.create_session(token, user_id, ip_address, expires_at)
    return token


def extract_token_from_request(request: Request) -> str | None:
    cookie_tok = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_tok:
        return cookie_tok
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    query_tok = request.query_params.get("token", "").strip()
    if query_tok:
        return query_tok
    return None


def get_current_user(request: Request) -> dict[str, Any]:
    token = extract_token_from_request(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    user = db.get_session_user(token)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
        )
    return user


def require_permission(
    screen: str | None = None,
    right: str | None = None,
    admin_only: bool = False,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def _checker(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if user.get("is_admin"):
            return user
        if admin_only and "admin" not in user.get("screens", []):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Admin access required",
            )
        if screen and screen not in user.get("screens", []):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access to '{screen}' screen is not permitted",
            )
        if right and right not in user.get("rights", []):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"'{right}' permission is required",
            )
        return user

    return _checker


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_odoo_api_key(label: str) -> tuple[str, dict[str, Any]]:
    raw_key = "odoo_" + secrets.token_urlsafe(28)
    prefix = raw_key[:12] + "..."
    record = db.create_odoo_api_key(label=label, key_prefix=prefix, key_hash=hash_api_key(raw_key))
    return raw_key, record


def require_odoo_api_key(request: Request) -> dict[str, Any]:
    raw_key = (
        request.headers.get("X-Odoo-API-Key")
        or request.query_params.get("api_key")
        or ""
    ).strip()
    if not raw_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Odoo API key required (X-Odoo-API-Key header or api_key query param)",
        )
    rec = db.verify_odoo_api_key(hash_api_key(raw_key))
    if not rec:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked Odoo API key",
        )
    return rec

