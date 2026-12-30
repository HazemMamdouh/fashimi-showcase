"""Accounts, sign-in, profile and reference photos."""

import contextlib
import ipaddress
import re
import secrets
import time
import unicodedata
from datetime import date, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.security import OAuth2PasswordRequestForm
from psycopg import errors
from pydantic import BaseModel, EmailStr, Field, model_validator

from .. import mail
from ..ai.base import ProviderError
from ..ai.factory import get_stylist
from ..config import get_settings
from ..db import Conn, transaction
from ..imaging.uploads import on_white, read_upload, to_jpeg
from ..security import (
    UserId,
    hash_password,
    issue_access_token,
    issue_link_token,
    password_problem,
    peek_link_token,
    redeem_link_token,
    verify_password,
)
from ..storage import get_storage, media_type
from . import pages

router = APIRouter(tags=["users"])
MAX_FAILURES = 8
SAME_ANSWER = "If that address has an account, the email is on its way."
MIN_AGE = 18  # the app draws people's bodies
LEET = str.maketrans("01!34@$57+", "oiieaasstt")


def _age(born: date) -> int:
    today = date.today()
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


class SignUp(BaseModel):
    email: EmailStr
    password: str
    username: str | None = Field(None, pattern="^[A-Za-z0-9_]{3,30}$")


class EmailOnly(BaseModel):
    email: EmailStr


class ChangePassword(BaseModel):
    current_password: str
    new_password: str


class ChangeUsername(BaseModel):
    new_username: str = Field(pattern="^[A-Za-z0-9_]{3,30}$")


class ChangeEmail(BaseModel):
    new_email: EmailStr


class PersonalInfo(BaseModel):
    """All fields are optional: onboarding saves one screen at a time."""

    full_name: str | None = Field(None, max_length=120)
    birthdate: date | None = None
    country: str | None = Field(None, max_length=80)
    city: str | None = Field(None, max_length=80)
    gender: Literal["female", "male", "other"] | None = None
    height_cm: float | None = Field(None, ge=80, le=250)
    weight_kg: float | None = Field(None, ge=25, le=350)
    top_size: str | None = Field(None, max_length=12)
    bottom_size: str | None = Field(None, max_length=12)
    footwear_size: str | None = Field(None, max_length=12)
    one_piece_size: str | None = Field(None, max_length=12)
    size_system: Literal["UK", "EU", "US"] | None = None
    jacket_size: str | None = Field(None, max_length=12)
    chest_cm: float | None = Field(None, ge=50, le=200)
    waist_cm: float | None = Field(None, ge=40, le=200)
    hip_cm: float | None = Field(None, ge=50, le=200)
    inseam_cm: float | None = Field(None, ge=40, le=120)
    fits: list[str] | None = Field(None, max_length=20)
    brands: list[str] | None = Field(None, max_length=30)
    style_preferences: list[str] | None = Field(None, max_length=12)

    @model_validator(mode="after")
    def _lists_are_not_null(self) -> "PersonalInfo":
        for name in ("brands", "style_preferences", "fits"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} must be a list")
        if self.birthdate and _age(self.birthdate) < MIN_AGE:
            raise ValueError(f"You must be at least {MIN_AGE} to use Fashimi")
        return self


DELETION_REASONS = [
    "I found a better app or service",
    "Some key features I wanted are missing",
    "I have privacy or data security concerns",
    "I receive too many emails or notifications",
    "I didn't find it useful for my needs",
    "It's too expensive or not worth the value",
    "I don't have time to use it right now",
    "Other (please specify)",
]


class DeleteAccount(BaseModel):
    password: str
    reasons: list[str] = Field(min_length=1)
    satisfaction: int = Field(ge=1, le=5)
    other_text: str | None = Field(None, max_length=1000)

    @model_validator(mode="after")
    def _check(self) -> "DeleteAccount":
        if set(self.reasons) - set(DELETION_REASONS):
            raise ValueError("Unknown reason")
        if DELETION_REASONS[-1] in self.reasons and not self.other_text:
            raise ValueError("Tell us more when you choose Other")
        return self


# --- Usernames -------------------------------------------------------------------------------------


def _fold(name: str) -> str:
    """Undoes accents, separators and leetspeak, so 'Adm1n_' reads as 'admin'."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", name.lower()) if not unicodedata.combining(c))
    return re.sub(r"[^a-z]", "", plain.translate(LEET))


def _check_username(conn: Conn, username: str) -> None:
    hit = conn.execute(
        "SELECT 1 FROM forbidden_username_terms WHERE enabled AND position(term IN %s) > 0 LIMIT 1",
        (_fold(username),),
    ).fetchone()
    if hit:
        raise HTTPException(400, "That username is reserved. Choose another one.")


def _free_username(conn: Conn, email: str) -> str:
    base = re.sub(r"[^A-Za-z0-9]+", "_", email.split("@")[0]).strip("_")[:20]
    with contextlib.suppress(HTTPException):
        _check_username(conn, base)
        if len(base) >= 3 and not conn.execute("SELECT 1 FROM users WHERE username = %s", (base,)).fetchone():
            return base
    return f"user_{secrets.token_hex(5)}"


# --- Sign-up and sign-in ---------------------------------------------------------------------------


def _verification_mail(email: str, token: str) -> None:
    link = f"{get_settings().public_url}/auth/verify?token={token}"
    mail.send(
        email, "Confirm your email", "Confirm your address to open your closet. The link works for one hour.", link
    )


@router.post("/create-user", status_code=201)
def create_user(body: SignUp) -> dict[str, Any]:
    if problem := password_problem(body.password, body.email, body.username or ""):
        raise HTTPException(400, problem)
    hashed = hash_password(body.password)
    try:
        with transaction() as conn:
            if body.username:
                _check_username(conn, body.username)
            username = body.username or _free_username(conn, body.email)
            row = conn.execute(
                "INSERT INTO users (email, username, password_hash) VALUES (%s, %s, %s) RETURNING id, email, username",
                (body.email, username, hashed),
            ).fetchone()
            assert row  # noqa: S101
            token = issue_link_token(conn, row["id"], "verify_email", timedelta(hours=1))
    except errors.UniqueViolation as exc:
        field = "username" if "username" in (exc.diag.constraint_name or "") else "email"
        raise HTTPException(409, f"That {field} is already taken.") from exc
    _verification_mail(row["email"], token)
    return {"user_id": row["id"], "email": row["email"], "username": row["username"], "message": "Check your email."}


@router.get("/auth/verify", response_class=HTMLResponse)
def verify_email(token: str) -> HTMLResponse:
    with transaction() as conn:
        found = redeem_link_token(conn, token, "verify_email")
        if not found:
            return pages.expired()
        conn.execute("UPDATE users SET is_verified = true WHERE id = %s", (found["user_id"],))
    return pages.message("Email confirmed", "Your account is ready. Sign in to start.")


@router.post("/auth/resend-verification", status_code=202)
def resend_verification(body: EmailOnly) -> dict[str, str]:
    with transaction() as conn:
        user = conn.execute(
            "SELECT id, email FROM users WHERE email = %s AND NOT is_verified", (body.email,)
        ).fetchone()
        token = issue_link_token(conn, user["id"], "verify_email", timedelta(hours=1)) if user else None
    if user and token:
        _verification_mail(user["email"], token)
    return {"message": SAME_ANSWER}


@router.post("/token")
def sign_in(form: Annotated[OAuth2PasswordRequestForm, Depends()]) -> dict[str, Any]:
    """Accepts an email or a username. OAuth2 password form, so the interactive docs can sign in too."""
    identifier = form.username.strip()[:320]
    with transaction() as conn:
        failures = conn.execute(
            "SELECT count(*) AS n FROM login_failures WHERE identifier = %s AND failed_at > now() - interval '15 minutes'",
            (identifier,),
        ).fetchone()
        user = conn.execute(
            "SELECT id, password_hash, is_verified, token_version FROM users WHERE email = %s OR username = %s",
            (identifier, identifier),
        ).fetchone()
    if failures and failures["n"] >= MAX_FAILURES:
        raise HTTPException(429, "Too many attempts. Wait 15 minutes or reset your password.")
    if not verify_password(form.password, user["password_hash"] if user else None):
        with transaction() as conn:
            conn.execute("INSERT INTO login_failures (identifier) VALUES (%s)", (identifier,))
        raise HTTPException(401, "The email or password is wrong.")
    assert user  # noqa: S101
    if not user["is_verified"]:
        raise HTTPException(403, "Confirm your email first.")
    with transaction() as conn:
        conn.execute("DELETE FROM login_failures WHERE identifier = %s", (identifier,))
    return {
        "access_token": issue_access_token(user["id"], "user", ver=user["token_version"]),
        "token_type": "bearer",
        "expires_in": get_settings().access_token_minutes * 60,
    }


# --- Passwords, username and email -----------------------------------------------------------------


def _set_password(conn: Conn, user_id: int, password: str) -> None:
    conn.execute(
        "UPDATE users SET password_hash = %s, token_version = token_version + 1 WHERE id = %s",
        (hash_password(password), user_id),
    )


def _account(conn: Conn, user_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM users WHERE id = %s", (user_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Account not found.")
    return row


@router.post("/user/change-password")
def change_password(body: ChangePassword, user_id: UserId) -> dict[str, str]:
    with transaction() as conn:
        me = _account(conn, user_id)
        if not verify_password(body.current_password, me["password_hash"]):
            raise HTTPException(400, "The current password is wrong.")
        if problem := password_problem(body.new_password, me["email"], me["username"]):
            raise HTTPException(400, problem)
        _set_password(conn, user_id, body.new_password)
    return {"message": "Password changed. Sign in again on every device."}


def _client_ip(request: Request) -> str | None:
    try:
        return str(ipaddress.ip_address(request.client.host)) if request.client else None
    except ValueError:
        return None


@router.post("/user/forgot-password", status_code=202)
def forgot_password(body: EmailOnly, request: Request) -> dict[str, str]:
    """Answers the same whether or not the account exists."""
    with transaction() as conn:
        user = conn.execute("SELECT id, email FROM users WHERE email = %s", (body.email,)).fetchone()
        token = (
            issue_link_token(conn, user["id"], "reset_password", timedelta(minutes=15), ip=_client_ip(request))
            if user
            else None
        )
    if user and token:
        link = f"{get_settings().public_url}/user/reset-password?token={token}"
        mail.send(user["email"], "Reset your password", "Choose a new password. The link works for 15 minutes.", link)
    return {"message": SAME_ANSWER}


RESET_FIELDS = (
    "<label for=p>New password</label><input id=p name=new_password type=password autocomplete=new-password required>"
    "<label for=c>Repeat it</label><input id=c name=confirm_password type=password autocomplete=new-password required>"
)


def _reset_form(token: str, problem: str = "") -> HTMLResponse:
    return pages.form("Choose a new password", "/user/reset-password", token, RESET_FIELDS, "Save password", problem)


@router.get("/user/reset-password", response_class=HTMLResponse)
def reset_password_form(token: str) -> HTMLResponse:
    with transaction() as conn:
        valid = peek_link_token(conn, token, "reset_password")
    return _reset_form(token) if valid else pages.expired()


@router.post("/user/reset-password", response_class=HTMLResponse)
def reset_password(
    token: Annotated[str, Form()], new_password: Annotated[str, Form()], confirm_password: Annotated[str, Form()]
) -> HTMLResponse:
    with transaction() as conn:
        found = peek_link_token(conn, token, "reset_password")
        if not found:
            return pages.expired()
        me = _account(conn, found["user_id"])
        problem = password_problem(new_password, me["email"], me["username"])
        if new_password != confirm_password:
            problem = "The two passwords are different."
        if problem:
            return _reset_form(token, problem)
        if not redeem_link_token(conn, token, "reset_password"):
            return pages.expired()
        _set_password(conn, me["id"], new_password)
        # The link proves control of the mailbox.
        conn.execute("UPDATE users SET is_verified = true WHERE id = %s", (me["id"],))
        conn.execute("DELETE FROM login_failures WHERE identifier IN (%s, %s)", (me["email"], me["username"]))
    return pages.message("Password changed", "Sign in with your new password.")


@router.post("/user/change-username")
def change_username(body: ChangeUsername, user_id: UserId) -> dict[str, str]:
    try:
        with transaction() as conn:
            conn.execute("SELECT 1 FROM users WHERE id = %s FOR UPDATE", (user_id,))
            gate = conn.execute("SELECT * FROM can_change_username(%s)", (user_id,)).fetchone()
            if gate and not gate["allowed"]:
                days = -(-gate["seconds_remaining"] // 86400)
                raise HTTPException(429, f"You can change your username again in {days} days.")
            _check_username(conn, body.new_username)
            conn.execute("UPDATE users SET username = %s WHERE id = %s", (body.new_username, user_id))
    except errors.UniqueViolation as exc:
        raise HTTPException(409, "That username is already taken.") from exc
    return {"username": body.new_username}


@router.post("/user/change-email/request", status_code=202)
def request_email_change(body: ChangeEmail, user_id: UserId) -> dict[str, str]:
    """The approval goes to the current address, so a stolen session cannot take the account over."""
    with transaction() as conn:
        me = _account(conn, user_id)
        if conn.execute("SELECT 1 FROM users WHERE email = %s", (body.new_email,)).fetchone():
            raise HTTPException(409, "That email is already in use.")
        token = issue_link_token(conn, user_id, "change_email", timedelta(hours=1), {"new_email": body.new_email})
    link = f"{get_settings().public_url}/auth/confirm-email-change?token={token}"
    mail.send(me["email"], "Approve your new email", f"Approve the change to {body.new_email}.", link)
    return {"message": "Check your current mailbox to approve the change."}


@router.get("/auth/confirm-email-change", response_class=HTMLResponse)
def confirm_email_change(token: str) -> HTMLResponse:
    try:
        with transaction() as conn:
            found = redeem_link_token(conn, token, "change_email")
            if not found:
                return pages.expired()
            conn.execute("UPDATE users SET email = %s WHERE id = %s", (found["payload"]["new_email"], found["user_id"]))
    except errors.UniqueViolation:
        return pages.message("Email not changed", "Another account took this address in the meantime.", 409)
    return pages.message("Email changed", "Use your new address the next time you sign in.")


# --- Account deletion: a 7-day grace period, then a purge ------------------------------------------


@router.get("/deletion-reasons")
def deletion_reasons() -> list[str]:
    return DELETION_REASONS


@router.post("/user/delete-account/request", status_code=202)
def request_deletion(body: DeleteAccount, user_id: UserId) -> dict[str, Any]:
    with transaction() as conn:
        me = _account(conn, user_id)
        if not verify_password(body.password, me["password_hash"]):
            raise HTTPException(400, "The password is wrong.")
        row = conn.execute(
            """
            UPDATE users SET deletion_requested_at = now(), deletion_effective_at = now() + interval '7 days',
                             deletion_reasons = %s, deletion_reason_text = %s, deletion_satisfaction = %s
            WHERE id = %s AND deletion_effective_at IS NULL
              AND (deletion_cooldown_until IS NULL OR deletion_cooldown_until < now())
            RETURNING deletion_effective_at
            """,
            (body.reasons, body.other_text, body.satisfaction, user_id),
        ).fetchone()
        if not row:
            raise HTTPException(409, "Deletion is already scheduled, or you cancelled one in the last 30 days.")
        token = issue_link_token(conn, user_id, "recover_account", timedelta(days=7))
    link = f"{get_settings().public_url}/auth/recover-account?token={token}"
    mail.send(me["email"], "Your account will be deleted", "Changed your mind? Keep your account within 7 days.", link)
    return {"effective_at": row["deletion_effective_at"]}


@router.get("/auth/recover-account", response_class=HTMLResponse)
def recover_form(token: str) -> HTMLResponse:
    with transaction() as conn:
        valid = peek_link_token(conn, token, "recover_account")
    if not valid:
        return pages.expired()
    return pages.form(
        "Keep your account?", "/auth/recover-account", token, "<p>This cancels the deletion.</p>", "Keep it"
    )


@router.post("/auth/recover-account", response_class=HTMLResponse)
def recover_account(token: Annotated[str, Form()]) -> HTMLResponse:
    with transaction() as conn:
        found = redeem_link_token(conn, token, "recover_account")
        if not found:
            return pages.expired()
        conn.execute(
            """
            UPDATE users SET deletion_requested_at = NULL, deletion_effective_at = NULL, deletion_reasons = NULL,
                             deletion_reason_text = NULL, deletion_satisfaction = NULL,
                             deletion_cooldown_until = now() + interval '30 days'
            WHERE id = %s
            """,
            (found["user_id"],),
        )
    return pages.message("Welcome back", "Your account stays exactly as it was.")


def purge_deleted_accounts() -> int:
    """Removes accounts whose grace period is over, with all rows and files. Run daily (`fashimi purge`)."""
    with transaction() as conn:
        gone = conn.execute("DELETE FROM users WHERE deletion_effective_at < now() RETURNING id").fetchall()
        conn.execute("DELETE FROM login_failures WHERE failed_at < now() - interval '1 day'")
        conn.execute("DELETE FROM one_time_tokens WHERE expires_at < now() - interval '30 days'")
    for row in gone:
        get_storage().delete_user(row["id"])
    return len(gone)


# --- Profile ---------------------------------------------------------------------------------------


@router.get("/user/user_details")
def user_details(user_id: UserId) -> dict[str, Any]:
    with transaction() as conn:
        me = _account(conn, user_id)
        conn.execute("SELECT open_cycle(%s)", (user_id,))
        limits = conn.execute(
            """
            SELECT l.item_scan_used, l.item_scan_limit, l.try_on_used, l.try_on_limit, s.tier_name AS plan
            FROM user_limits l
            JOIN LATERAL (SELECT tier_name FROM user_subscriptions WHERE user_id = l.user_id
                          AND effective_from <= CURRENT_DATE ORDER BY effective_from DESC LIMIT 1) s ON true
            WHERE l.user_id = %s AND l.cycle_start = date_trunc('month', now())::date
            """,
            (user_id,),
        ).fetchone()
    return {
        "user_id": me["id"],
        "username": me["username"],
        "email": me["email"],
        "deletion_effective_at": me["deletion_effective_at"],
        "usage": limits,
    }


@router.get("/user/personal-info")
def get_personal_info(user_id: UserId) -> dict[str, Any]:
    with transaction() as conn:
        row = conn.execute(
            "SELECT p.*, o.stage FROM user_personal_information p JOIN user_onboarding o USING (user_id) WHERE user_id = %s",
            (user_id,),
        ).fetchone()
    return {"stage": row.pop("stage") if row else 0, "data": row}


@router.post("/user/personal-info")
def set_personal_info(body: PersonalInfo, user_id: UserId) -> dict[str, Any]:
    """Saves only the fields that were sent. Column names come from the model, never from the request."""
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(400, "Nothing to save.")
    columns = list(changes)
    with transaction() as conn:
        _check_sizes(conn, user_id, changes)
        conn.execute(
            f"INSERT INTO user_personal_information (user_id, {', '.join(columns)}) "
            f"VALUES (%s{', %s' * len(columns)}) "
            f"ON CONFLICT (user_id) DO UPDATE SET {', '.join(f'{c} = EXCLUDED.{c}' for c in columns)}",
            (user_id, *changes.values()),
        )
    return get_personal_info(user_id)


SIZED = {"top": "top", "jacket": "jacket", "bottom": "bottom", "one_piece": "one_piece", "footwear": "footwear"}


def _check_sizes(conn: Conn, user_id: int, changes: dict[str, Any]) -> None:
    """A size must exist in the chart it claims to come from, or the avatar would be built on nothing."""
    labels = {g: changes.get(f"{g}_size") for g in SIZED if changes.get(f"{g}_size")}
    if not labels:
        return
    saved = (
        conn.execute(
            "SELECT size_system, gender FROM user_personal_information WHERE user_id = %s", (user_id,)
        ).fetchone()
        or {}
    )
    system = changes.get("size_system") or saved.get("size_system") or "UK"
    gender = changes.get("gender") or saved.get("gender")
    for garment, label in labels.items():
        known = conn.execute(
            "SELECT 1 FROM size_charts WHERE size_range = %s AND garment = %s AND size_system = %s AND label = %s",
            ("men" if gender == "male" else "women", garment, system, label),
        ).fetchone()
        if not known:
            raise HTTPException(422, f"{label} is not a {system} {garment.replace('_', '-')} size.")


@router.get("/user/size-options")
def size_options(system: Literal["UK", "EU", "US"], gender: Literal["female", "male", "other"]) -> dict[str, list[str]]:
    """The labels to offer for each garment, smallest first."""
    with transaction() as conn:
        rows = conn.execute(
            "SELECT garment, array_agg(label ORDER BY position) AS labels FROM size_charts "
            "WHERE size_range = %s AND size_system = %s GROUP BY garment",
            ("men" if gender == "male" else "women", system),
        ).fetchall()
    return {r["garment"]: r["labels"] for r in rows}


@router.get("/user/measurements")
def measurements(user_id: UserId) -> dict[str, Any]:
    """The body the avatar is built on, and whether each girth was measured, read from a size, or estimated."""
    with transaction() as conn:
        row = conn.execute("SELECT * FROM body_measurements(%s)", (user_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Add your details first.")
    return row


Shot = Literal["profile", "faceshot", "bodyshot"]
SHOT_COLUMN = {
    "profile": "profile_image_path",
    "faceshot": "face_shot_image_path",
    "bodyshot": "body_shot_image_path",
}


@router.post("/user/upload-image")
def upload_image(
    field: Annotated[Shot, Form()], image: Annotated[UploadFile, File()], user_id: UserId
) -> dict[str, str]:
    picture = on_white(read_upload(image))
    if field != "profile":
        # Phones do not always write EXIF, so the model also says which way is up. Without a check, no avatar.
        try:
            check = get_stylist().check_photo(picture)
        except ProviderError as exc:
            raise HTTPException(502, "Could not check the photo. Try again.") from exc
        picture = picture.rotate(-check.rotate_clockwise, expand=True)
        if field == "faceshot" and not check.face_visible:
            raise HTTPException(422, "We could not see your face. Look at the camera, in good light, and move closer.")
        if not check.appears_adult:
            raise HTTPException(
                422, "Avatars are for adults only, and this photo did not look like one. Try another photo."
            )
    key = f"{user_id}/shots/{field}_{time.time_ns()}.jpg"  # a new key each time: old renders keep their source
    get_storage().put(key, to_jpeg(picture, 1536))
    column = SHOT_COLUMN[field]
    with transaction() as conn:
        conn.execute(
            f"INSERT INTO user_personal_information (user_id, {column}) VALUES (%s, %s) "
            f"ON CONFLICT (user_id) DO UPDATE SET {column} = EXCLUDED.{column}",
            (user_id, key),
        )
    return {"message": "Photo saved."}


@router.get("/user/image")
def get_user_image(field: Shot, user_id: UserId) -> Response:
    with transaction() as conn:
        row = conn.execute(
            f"SELECT {SHOT_COLUMN[field]} AS path FROM user_personal_information WHERE user_id = %s", (user_id,)
        ).fetchone()
    if not row or not row["path"]:
        raise HTTPException(404, "No photo yet.")
    return image_response(row["path"])


def image_response(key: str) -> Response:
    try:
        data = get_storage().get(key)
    except FileNotFoundError as exc:
        raise HTTPException(404, "The image file is missing.") from exc
    return Response(data, media_type=media_type(key), headers={"Cache-Control": "private, max-age=300"})
