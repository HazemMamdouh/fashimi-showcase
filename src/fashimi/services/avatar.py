"""Avatars and virtual try-on.

Request path: validate, check the cache, charge the quota, insert the look, enqueue the job. All of that
is one short transaction. Models only ever run in the worker.
"""

import io
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Response
from PIL import Image
from psycopg import errors
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ..ai.base import AvatarBrief, Body, OutfitRequest, TryOnBrief
from ..ai.factory import get_image_model, get_stylist
from ..db import Conn, move_row, transaction
from ..imaging import matting
from ..imaging.uploads import to_png
from ..jobs import HANDLERS, Finish, Handler, Job, PermanentError, enqueue
from ..quotas import consume, refund
from ..recommender import policy, poses
from ..security import UserId
from ..storage import get_storage
from .users import image_response

router = APIRouter(prefix="/avatar", tags=["avatar"])
CANVAS = (1024, 1536)
CLOSET_FIELDS = (
    "id, name, type, color, color_hex, size, event, style, occasion, weather, description, tags, is_favorite, "
    "formality, embedding"
)
LOOK_FIELDS = "try_on_id, kind, avatar_id, name, style, occasion, items_used, pose, direction->>'pose' AS pose_text, status, error, is_active, is_favorite, created_at"


class Look(BaseModel):
    try_on_id: int
    kind: Literal["avatar", "try_on"]
    avatar_id: int | None
    name: str
    style: str | None
    occasion: str | None
    items_used: list[int]
    pose: str
    pose_text: str | None = None
    status: Literal["In Progress", "Completed", "Failed"]
    error: str | None
    is_active: bool
    is_favorite: bool
    created_at: datetime


class LookStarted(BaseModel):
    look: Look
    job_id: int | None = Field(None, description="Empty when the look was already rendered or is in progress")
    cached: bool = False
    usage: str | None = None
    rationale: str | None = None
    breakdown: dict[str, float] | None = Field(None, description="The recommender's score per signal")


class TryOnRequest(BaseModel):
    item_ids: list[int] = Field(min_length=1, max_length=8)
    pose: str = Field("suggested", description="An id from GET /avatar/poses, or 'suggested'")


class LookFilter(BaseModel):
    kind: Literal["avatar", "try_on"] | None = None
    is_favorite: bool | None = None
    style: str | None = None
    occasion: str | None = None
    include_failed: bool = False
    items_used: list[int] | None = Field(None, description="Looks that contain all of these garments")
    created_from: datetime | None = None
    created_to: datetime | None = None
    order: Literal["asc", "desc"] = "desc"
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)


class LookUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=60)
    style: str | None = Field(None, max_length=40)
    occasion: str | None = Field(None, max_length=40)


def _profile(conn: Conn, user_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM user_personal_information WHERE user_id = %s", (user_id,)).fetchone()
    if not row or not row["face_shot_image_path"]:
        raise HTTPException(409, "Add a selfie first.")
    return row


def load_closet(conn: Conn, user_id: int) -> list[dict[str, Any]]:
    """Garments that are ready to wear: owned, with a finished picture."""
    return conn.execute(
        f"SELECT {CLOSET_FIELDS} FROM closet_items WHERE user_id = %s AND is_owned "
        "AND preview_status = 'Completed' ORDER BY id LIMIT 300",
        (user_id,),
    ).fetchall()


def _open(key: str) -> Image.Image:
    image = Image.open(io.BytesIO(get_storage().get(key)))
    image.load()
    return image


# --- Avatar ----------------------------------------------------------------------------------------


@router.post("/generate", response_model=LookStarted, status_code=202)
def generate_avatar(user_id: UserId) -> dict[str, Any]:
    get_image_model("avatar")  # fails here, before the charge, when none is connected
    try:
        with transaction() as conn:
            _profile(conn, user_id)
            charge = consume(conn, user_id, "try_on")
            look = conn.execute(
                f"INSERT INTO user_try_ons (user_id, kind, name) VALUES (%s, 'avatar', 'My avatar') RETURNING {LOOK_FIELDS}",
                (user_id,),
            ).fetchone()
            assert look  # noqa: S101
            job_id = enqueue(conn, "avatar", user_id, look["try_on_id"], {"cycle": str(charge.cycle)})
    except errors.UniqueViolation as exc:  # one_avatar_in_flight; the charge rolled back with it
        raise HTTPException(409, "Your avatar is already being made.") from exc
    return {"look": look, "job_id": job_id, "usage": f"{charge.used}/{charge.limit}"}


def _activate(conn: Conn, user_id: int, try_on_id: int) -> dict[str, Any] | None:
    """Takes the current look off and puts this one on. Locks the user, so two requests queue up."""
    conn.execute("SELECT 1 FROM users WHERE id = %s FOR UPDATE", (user_id,))
    conn.execute("UPDATE user_try_ons SET is_active = false WHERE user_id = %s AND is_active", (user_id,))
    return conn.execute(
        f"UPDATE user_try_ons SET is_active = true WHERE try_on_id = %s AND user_id = %s AND status = 'Completed' "
        f"RETURNING {LOOK_FIELDS}",
        (try_on_id, user_id),
    ).fetchone()


def _complete_look(conn: Conn, job: Job, key: str) -> None:
    conn.execute(
        "UPDATE user_try_ons SET status = 'Completed', error = NULL, try_on_path = %s WHERE try_on_id = %s",
        (key, job.subject_id),
    )
    _activate(conn, job.user_id, job.subject_id)


def _body(conn: Conn, user_id: int, gender: str | None) -> Body:
    row = conn.execute("SELECT * FROM body_measurements(%s)", (user_id,)).fetchone()
    assert row  # noqa: S101
    numbers = {k: float(v) for k, v in row.items() if k != "sources"}
    return Body(gender=gender or "other", sources=row["sources"], **numbers)


def _run_avatar(job: Job) -> Finish:
    with transaction() as conn:
        profile = _profile(conn, job.user_id)
        body = _body(conn, job.user_id, profile["gender"])
    selfie = _open(profile["face_shot_image_path"])
    full_body = _open(profile["body_shot_image_path"]) if profile["body_shot_image_path"] else None
    job.stage("Load selfie and measurements", f"{body.chest_cm:.0f}, {body.waist_cm:.0f}, {body.hip_cm:.0f} cm")
    model = get_image_model("avatar")
    drawn = model.render_avatar(AvatarBrief(selfie, body, full_body))
    job.stage("Render avatar", model.name)
    final = matting.fit_canvas(matting.cut_out(drawn), *CANVAS)
    job.stage("Remove background")
    key = f"{job.user_id}/looks/{job.subject_id}.png"
    get_storage().put(key, to_png(final))
    job.stage("Store image")

    def finish(conn: Conn) -> None:
        _complete_look(conn, job, key)

    return finish


def _look_failed(conn: Conn, job: Job, message: str) -> None:
    conn.execute(
        "UPDATE user_try_ons SET status = 'Failed', error = %s WHERE try_on_id = %s", (message, job.subject_id)
    )
    refund(conn, job.user_id, "try_on", job.payload["cycle"])


HANDLERS["avatar"] = Handler(_run_avatar, _look_failed)


# --- Try-on ----------------------------------------------------------------------------------------


def _find_render(conn: Conn, user_id: int, avatar_id: int, items: list[int], pose: str) -> dict[str, Any] | None:
    return conn.execute(
        f"SELECT {LOOK_FIELDS} FROM user_try_ons WHERE user_id = %s AND avatar_id = %s AND items_used = %s::bigint[] "
        "AND pose = %s AND kind = 'try_on' AND status <> 'Failed'",
        (user_id, avatar_id, items, pose),
    ).fetchone()


def start_try_on(user_id: int, item_ids: list[int], pose: str = "suggested") -> dict[str, Any]:
    wanted = sorted(set(item_ids))
    if pose != "suggested" and pose not in poses.BY_ID:
        raise HTTPException(422, "Unknown pose.")
    _, model = get_stylist(), get_image_model("try_on")
    try:
        with transaction() as conn:
            _profile(conn, user_id)
            avatar = conn.execute(
                "SELECT try_on_id FROM user_try_ons WHERE user_id = %s AND kind = 'avatar' AND status = 'Completed' "
                "ORDER BY try_on_id DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            if not avatar:
                raise HTTPException(409, "Create your avatar first.")
            items = conn.execute(
                f"SELECT {CLOSET_FIELDS}, preview_status FROM closet_items WHERE user_id = %s AND id = ANY(%s)",
                (user_id, wanted),
            ).fetchall()
            if len(items) != len(wanted):
                raise HTTPException(404, "Some of these garments are not in your closet.")
            if not policy.is_complete(items):
                raise HTTPException(422, "An outfit needs a top and a bottom, or a one-piece.")
            if any(i["type"] in getattr(model, "not_worn", ()) for i in items):
                raise HTTPException(422, "Underwear and swimwear stay in the closet: they are not used in a try-on.")
            if any(i["preview_status"] != "Completed" for i in items):
                raise HTTPException(409, "One of these garments has no picture yet.")
            if hit := _find_render(conn, user_id, avatar["try_on_id"], wanted, pose):
                return {"look": hit, "cached": True}
            charge = consume(conn, user_id, "try_on")
            look = conn.execute(
                f"""
                INSERT INTO user_try_ons (user_id, kind, avatar_id, name, items_used, pose)
                VALUES (%s, 'try_on', %s, 'New look', %s, %s) RETURNING {LOOK_FIELDS}
                """,
                (user_id, avatar["try_on_id"], wanted, pose),
            ).fetchone()
            assert look  # noqa: S101
            job_id = enqueue(conn, "try_on", user_id, look["try_on_id"], {"cycle": str(charge.cycle)})
    except errors.UniqueViolation:
        # A parallel request inserted the same look first. Ours rolled back, charge included.
        with transaction() as conn:
            hit = _find_render(conn, user_id, avatar["try_on_id"], wanted, pose)
        if not hit:
            raise HTTPException(409, "This look is being updated. Try again.") from None
        return {"look": hit, "cached": True}
    return {"look": look, "job_id": job_id, "usage": f"{charge.used}/{charge.limit}"}


@router.post("/try_on", response_model=LookStarted, status_code=202)
def try_on(body: TryOnRequest, user_id: UserId) -> dict[str, Any]:
    return start_try_on(user_id, body.item_ids, body.pose)


def _run_try_on(job: Job) -> Finish:
    with transaction() as conn:
        look = conn.execute(
            """
            SELECT t.items_used, t.pose, a.try_on_path AS avatar_path FROM user_try_ons t
            LEFT JOIN LATERAL (
                SELECT try_on_path FROM user_try_ons WHERE try_on_id = t.avatar_id
                UNION ALL SELECT try_on_path FROM archive_try_ons WHERE try_on_id = t.avatar_id
            ) a ON true
            WHERE t.try_on_id = %s
            """,
            (job.subject_id,),
        ).fetchone()
        if not look:
            raise PermanentError("The look was removed.")
        items = conn.execute(
            f"SELECT {CLOSET_FIELDS}, image_path FROM closet_items WHERE id = ANY(%s) AND user_id = %s",
            (look["items_used"], job.user_id),
        ).fetchall()
        profile = _profile(conn, job.user_id)
    if len(items) != len(look["items_used"]) or not look["avatar_path"]:
        raise PermanentError("A garment or the avatar was removed before the render started.")
    ordered = policy.layer_order(items)
    pictures = [(item, _open(item["image_path"])) for item in ordered]
    avatar = _open(look["avatar_path"])
    job.stage("Load avatar and garments", f"{len(pictures)} garments")
    stylist, model = get_stylist(), get_image_model("try_on")
    described = [
        {k: i[k] for k in ("id", "name", "type", "color", "style", "occasion", "description")} for i in ordered
    ]
    direction = stylist.direct_look(profile, described)
    chosen = poses.BY_ID.get(look["pose"])
    if chosen is None and getattr(model, "fixed_poses", False):
        chosen = poses.suggest(direction.occasion)
    if chosen:
        direction = direction.model_copy(update={"pose": chosen.instruction})
    job.stage("Name the look, pick the pose", stylist.name)
    drawn = model.render_try_on(TryOnBrief(avatar, pictures, direction))
    job.stage("Render try-on", model.name)
    final = matting.fit_canvas(matting.cut_out(drawn), *CANVAS)
    job.stage("Remove background")
    key = f"{job.user_id}/looks/{job.subject_id}.png"
    get_storage().put(key, to_png(final))
    job.stage("Store image")

    def finish(conn: Conn) -> None:
        conn.execute(
            "UPDATE user_try_ons SET name = %s, style = %s, occasion = %s, direction = %s WHERE try_on_id = %s",
            (direction.name, direction.style, direction.occasion, Jsonb(direction.model_dump()), job.subject_id),
        )
        _complete_look(conn, job, key)

    return finish


HANDLERS["try_on"] = Handler(_run_try_on, _look_failed)


# --- Outfit generation -----------------------------------------------------------------------------


@router.get("/poses")
def list_poses() -> list[dict[str, str]]:
    return [{"id": p.id, "name": p.name} for p in poses.POSES]


def suggest_outfits(conn: Conn, user_id: int, request: OutfitRequest, limit: int = 3) -> list[policy.Suggestion]:
    """Reads the closet, the user's taste and their latest looks, and asks the recommender."""
    profile = conn.execute(
        "SELECT style_preferences FROM user_personal_information WHERE user_id = %s", (user_id,)
    ).fetchone()
    recent = conn.execute(
        "SELECT items_used FROM user_try_ons WHERE user_id = %s AND kind = 'try_on' AND status = 'Completed' "
        "ORDER BY try_on_id DESC LIMIT 6",
        (user_id,),
    ).fetchall()
    taste = policy.Taste(profile["style_preferences"] if profile else [], [r["items_used"] for r in recent])
    return policy.recommend(request, load_closet(conn, user_id), taste, limit)


NO_OUTFIT = "Your closet needs a top and a bottom, or a dress, before I can build an outfit."


@router.post("/ai_generate_outfit", response_model=LookStarted, status_code=202)
def generate_outfit(body: OutfitRequest, user_id: UserId) -> dict[str, Any]:
    with transaction() as conn:
        _profile(conn, user_id)
        found = suggest_outfits(conn, user_id, body, limit=1)
    if not found:
        raise HTTPException(422, NO_OUTFIT)
    best = found[0]
    return {**start_try_on(user_id, best.item_ids), "rationale": best.rationale, "breakdown": best.breakdown}


# --- Looks -----------------------------------------------------------------------------------------


@router.get("/current", response_model=Look | None)
def current_look(user_id: UserId) -> dict[str, Any] | None:
    with transaction() as conn:
        return conn.execute(
            f"SELECT {LOOK_FIELDS} FROM user_try_ons WHERE user_id = %s AND is_active", (user_id,)
        ).fetchone()


@router.get("/check_try_on_status/{try_on_id}", response_model=Look)
def look_status(try_on_id: int, user_id: UserId) -> dict[str, Any]:
    with transaction() as conn:
        row = conn.execute(
            f"SELECT {LOOK_FIELDS} FROM user_try_ons WHERE try_on_id = %s AND user_id = %s", (try_on_id, user_id)
        ).fetchone()
    if not row:
        raise HTTPException(404, "Look not found.")
    return row


@router.get("/get_try_on_avatar/{try_on_id}")
def look_image(try_on_id: int, user_id: UserId) -> Response:
    with transaction() as conn:
        row = conn.execute(
            "SELECT try_on_path FROM user_try_ons WHERE try_on_id = %(id)s AND user_id = %(user)s UNION ALL "
            "SELECT try_on_path FROM archive_try_ons WHERE try_on_id = %(id)s AND user_id = %(user)s",
            {"id": try_on_id, "user": user_id},
        ).fetchone()
    if not row or not row["try_on_path"]:
        raise HTTPException(404, "No picture yet.")
    return image_response(row["try_on_path"])


def _search(user_id: int, f: LookFilter, table: Literal["user_try_ons", "archive_try_ons"]) -> list[dict[str, Any]]:
    where, params = ["user_id = %s"], [user_id]  # type: tuple[list[str], list[Any]]
    for column in ("kind", "is_favorite", "style", "occasion"):
        if (value := getattr(f, column)) is not None:
            where.append(f"{column} = %s")
            params.append(value)
    if not f.include_failed:
        where.append("status <> 'Failed'")
    if f.items_used:
        where.append("items_used @> %s::bigint[]")
        params.append(f.items_used)
    if f.created_from:
        where.append("created_at >= %s")
        params.append(f.created_from)
    if f.created_to:
        where.append("created_at < %s")
        params.append(f.created_to)
    with transaction() as conn:
        return conn.execute(
            f"SELECT {LOOK_FIELDS} FROM {table} WHERE {' AND '.join(where)} "
            f"ORDER BY created_at {f.order}, try_on_id {f.order} LIMIT %s OFFSET %s",
            (*params, f.limit, f.offset),
        ).fetchall()


@router.post("/try_ons/search", response_model=list[Look])
def search_looks(user_id: UserId, filters: LookFilter | None = None) -> list[dict[str, Any]]:
    return _search(user_id, filters or LookFilter(), "user_try_ons")


@router.post("/archive_try_ons/search", response_model=list[Look])
def search_archive(user_id: UserId, filters: LookFilter | None = None) -> list[dict[str, Any]]:
    return _search(user_id, filters or LookFilter(), "archive_try_ons")


@router.post("/try_ons/{try_on_id}/activate", response_model=Look)
def activate(try_on_id: int, user_id: UserId) -> dict[str, Any]:
    with transaction() as conn:
        row = _activate(conn, user_id, try_on_id)
        if not row:
            # Raising inside the transaction puts the previous look back on.
            raise HTTPException(409, "Only a finished look can be worn.")
    return row


@router.post("/try_ons/{try_on_id}/toggle_favorite", response_model=Look)
def toggle_favorite(try_on_id: int, user_id: UserId) -> dict[str, Any]:
    with transaction() as conn:
        row = conn.execute(
            f"UPDATE user_try_ons SET is_favorite = NOT is_favorite WHERE try_on_id = %s AND user_id = %s "
            f"RETURNING {LOOK_FIELDS}",
            (try_on_id, user_id),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Look not found.")
    return row


@router.patch("/try_ons/{try_on_id}", response_model=Look)
def modify_look(try_on_id: int, body: LookUpdate, user_id: UserId) -> dict[str, Any]:
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    if not changes:
        raise HTTPException(400, "Nothing to save.")
    with transaction() as conn:
        row = conn.execute(
            f"UPDATE user_try_ons SET {', '.join(f'{c} = %s' for c in changes)} WHERE try_on_id = %s AND user_id = %s "
            f"RETURNING {LOOK_FIELDS}",
            (*changes.values(), try_on_id, user_id),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Look not found.")
    return row


@router.post("/try_ons/{try_on_id}/archive", response_model=Look)
def archive_look(try_on_id: int, user_id: UserId) -> dict[str, Any]:
    condition = "try_on_id = %s AND user_id = %s AND NOT is_active AND status <> 'In Progress'"
    with transaction() as conn:
        if not move_row(conn, "user_try_ons", "archive_try_ons", condition, (try_on_id, user_id)):
            raise HTTPException(409, "You can delete a finished look that you are not wearing.")
        row = conn.execute(f"SELECT {LOOK_FIELDS} FROM archive_try_ons WHERE try_on_id = %s", (try_on_id,)).fetchone()
    assert row  # noqa: S101
    return row


# --- Jobs, for the live pipeline view --------------------------------------------------------------


@router.get("/jobs")
def recent_jobs(user_id: UserId, limit: int = 12) -> list[dict[str, Any]]:
    with transaction() as conn:
        return conn.execute(
            """
            SELECT id, kind, subject_id, status, attempts, stages, created_at,
                   (EXTRACT(EPOCH FROM COALESCE(finished_at, now()) - created_at) * 1000)::int AS total_ms
            FROM jobs WHERE user_id = %s ORDER BY id DESC LIMIT %s
            """,
            (user_id, min(max(limit, 1), 50)),
        ).fetchall()
