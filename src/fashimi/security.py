"""Passwords, access tokens and single-use emailed links."""

import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import bcrypt
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer
from psycopg.types.json import Jsonb

from .config import get_settings
from .db import Conn, transaction

ALGORITHM = "HS256"
user_scheme = OAuth2PasswordBearer(tokenUrl="token", scheme_name="User")
# Compared against when the account does not exist, so both cases take the same time.
DUMMY_HASH = bcrypt.hashpw(b"no such account", bcrypt.gensalt()).decode()


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str | None) -> bool:
    ok = bcrypt.checkpw(password.encode()[:72], (hashed or DUMMY_HASH).encode())
    return ok and hashed is not None


def password_problem(password: str, email: str = "", username: str = "") -> str | None:
    """The reason a password is not acceptable, or None."""
    if len(password) < 10:
        return "Use at least 10 characters."
    if len(password.encode()) > 72:
        return "Use at most 72 bytes."  # bcrypt ignores the rest
    if not (re.search(r"[A-Za-z]", password) and re.search(r"[^A-Za-z]", password)):
        return "Mix letters with digits or symbols."
    lowered = password.lower()
    for part in (email.split("@")[0], username):
        if len(part) >= 3 and part.lower() in lowered:
            return "Leave your email and username out of the password."
    return None


def issue_access_token(subject: int, audience: str, **claims: Any) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(subject),
        "aud": audience,
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_minutes),
        **claims,
    }
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), ALGORITHM)


def read_access_token(token: str, audience: str) -> dict[str, Any]:
    try:
        return jwt.decode(
            token,
            get_settings().jwt_secret.get_secret_value(),
            algorithms=[ALGORITHM],
            audience=audience,
            options={"require": ["exp", "sub", "aud"]},
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(401, "Sign in again.", {"WWW-Authenticate": "Bearer"}) from exc


def current_user_id(token: Annotated[str, Depends(user_scheme)]) -> int:
    claims = read_access_token(token, "user")
    with transaction() as conn:
        row = conn.execute("SELECT id, token_version FROM users WHERE id = %s", (claims["sub"],)).fetchone()
    if row is None or row["token_version"] != claims.get("ver"):
        raise HTTPException(401, "Sign in again.", {"WWW-Authenticate": "Bearer"})
    return row["id"]


UserId = Annotated[int, Depends(current_user_id)]


# --- Emailed links ---------------------------------------------------------------------------------


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_link_token(
    conn: Conn,
    user_id: int,
    purpose: str,
    ttl: timedelta,
    payload: dict[str, Any] | None = None,
    ip: str | None = None,
) -> str:
    """Creates a token and retires earlier unused ones of the same purpose. Only its hash is stored."""
    conn.execute(
        "UPDATE one_time_tokens SET consumed_at = now() WHERE user_id = %s AND purpose = %s AND consumed_at IS NULL",
        (user_id, purpose),
    )
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO one_time_tokens (user_id, purpose, token_hash, payload, expires_at, created_ip) "
        "VALUES (%s, %s, %s, %s, now() + %s, %s)",
        (user_id, purpose, _digest(token), Jsonb(payload or {}), ttl, ip),
    )
    return token


def peek_link_token(conn: Conn, token: str, purpose: str) -> dict[str, Any] | None:
    return conn.execute(
        "SELECT user_id, payload FROM one_time_tokens "
        "WHERE token_hash = %s AND purpose = %s AND consumed_at IS NULL AND expires_at > now()",
        (_digest(token), purpose),
    ).fetchone()


def redeem_link_token(conn: Conn, token: str, purpose: str) -> dict[str, Any] | None:
    """Uses the token up. A single UPDATE, so two clicks cannot both succeed."""
    return conn.execute(
        "UPDATE one_time_tokens SET consumed_at = now() "
        "WHERE token_hash = %s AND purpose = %s AND consumed_at IS NULL AND expires_at > now() "
        "RETURNING user_id, payload",
        (_digest(token), purpose),
    ).fetchone()
