"""The digital closet: scan, browse, edit, archive."""

import io
import logging
import uuid
from datetime import date, datetime
from datetime import time as clock
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, HTTPException, Response, UploadFile
from PIL import Image
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ..ai.base import GarmentAnalysis, GarmentType, ProviderError, Weather
from ..ai.factory import get_image_model, get_stylist
from ..db import Conn, move_row, transaction
from ..imaging import matting
from ..imaging.uploads import on_white, read_upload, to_jpeg, to_png
from ..jobs import HANDLERS, Finish, Handler, Job, PermanentError, enqueue
from ..quotas import consume, refund
from ..recommender.vectors import vectorise
from ..security import UserId
from ..storage import get_storage
from .users import image_response

log = logging.getLogger(__name__)
router = APIRouter(prefix="/closet", tags=["closet"])
CARD = (768, 1024)
SIZE_COLUMN = {
    "outerwear": "jacket_size",
    "bottom": "bottom_size",
    "footwear": "footwear_size",
    "one_piece": "one_piece_size",
    "headwear": None,
    "accessory": None,
}
COLUMNS = (
    "id, name, type, color, color_hex, size, brand, event, style, occasion, weather, description, tags, "
    "preview_status, is_favorite, is_owned, scan_id, created_at, updated_at"
)


class Item(BaseModel):
    id: int
    name: str
    type: GarmentType
    color: str | None
    color_hex: str | None
    size: str | None
    brand: str | None
    event: str | None
    style: str | None
    occasion: str | None
    weather: str | None
    description: str | None
    tags: list[str]
    preview_status: str
    is_favorite: bool
    is_owned: bool
    scan_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class ScanResult(BaseModel):
    items: list[Item] = Field(description="One entry per garment found in the photo")
    job_ids: list[int]
    usage: str


class ItemUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=80)
    type: GarmentType | None = None
    color: str | None = Field(None, max_length=60)
    size: str | None = Field(None, max_length=12)
    brand: str | None = Field(None, max_length=60)
    event: str | None = Field(None, max_length=40)
    style: str | None = Field(None, max_length=40)
    occasion: str | None = Field(None, max_length=40)
    weather: Weather | None = None
    description: str | None = Field(None, max_length=700)
    is_favorite: bool | None = None
    is_owned: bool | None = None


class Filters(BaseModel):
    """Values inside one field are alternatives. Different fields must all match."""

    type: list[GarmentType] | None = None
    color: list[str] | None = None
    size: list[str] | None = None
    event: list[str] | None = None
    style: list[str] | None = None
    occasion: list[str] | None = None
    weather: list[Weather] | None = None
    is_favorite: list[bool] | None = None
    is_owned: list[bool] | None = None
    tags: list[str] | None = Field(None, description="The item must have all of these tags")
    search: str | None = Field(None, max_length=80)
    limit: int = Field(60, ge=1, le=200)
    offset: int = Field(0, ge=0)


class EventIn(BaseModel):
    name: str = Field(max_length=120)
    date: date
    time: clock
    occasion: str = Field(max_length=40)
    location: str | None = Field(None, max_length=120)
    description: str | None = Field(None, max_length=500)


class EventOut(EventIn):
    id: int


def _reserve_scan(user_id: int) -> tuple[Any, dict[str, Any]]:
    with transaction() as conn:
        charge = consume(conn, user_id, "item_scan")
        sizes = conn.execute(
            "SELECT top_size, jacket_size, bottom_size, footwear_size, one_piece_size FROM user_personal_information WHERE user_id = %s",
            (user_id,),
        ).fetchone()
    return charge, sizes or {}


@router.post("/scan_item", response_model=ScanResult, status_code=202)
def scan_item(file: Annotated[UploadFile, File()], user_id: UserId) -> dict[str, Any]:
    """A vision model lists and describes every garment in the photo now. Each garment's own picture is then
    drawn in the background, from the photo and that description. One photo costs one scan."""
    stylist, _ = get_stylist(), get_image_model("garment")  # fails here, before the charge, when none is connected
    photo = on_white(read_upload(file))
    charge, sizes = _reserve_scan(user_id)
    try:
        described = stylist.find_garments(photo)
        if not described:
            raise HTTPException(422, "We could not find a garment in this photo. It was not counted.")
        scan_id, items, job_ids = uuid.uuid4(), [], []
        key = f"{user_id}/scans/{scan_id}.jpg"
        get_storage().put(key, to_jpeg(photo, 2048))
        with transaction() as conn:
            for found in described:
                column = SIZE_COLUMN.get(found.type, "top_size")
                item = insert_item(conn, user_id, found, sizes.get(column) if column else None, scan_id, key)
                payload = {"cycle": str(charge.cycle), "analysis": found.model_dump(), "scan_id": str(scan_id)}
                job_ids.append(enqueue(conn, "garment_preview", user_id, item["id"], payload))
                items.append(item)
    except Exception as exc:
        with transaction() as conn:
            refund(conn, user_id, "item_scan", charge.cycle)
        if isinstance(exc, ProviderError):
            log.warning("scan failed: %s", exc)
            raise HTTPException(502, "Could not read the photo. The scan was not counted; try again.") from exc
        raise
    return {"items": items, "job_ids": job_ids, "usage": f"{charge.used}/{charge.limit}"}


def insert_item(
    conn: Conn, user_id: int, found: GarmentAnalysis, size: str | None, scan_id: uuid.UUID, original: str
) -> dict[str, Any]:
    fields = found.model_dump()
    row = conn.execute(
        f"""
        INSERT INTO closet_items (user_id, name, type, color, color_hex, size, brand, event, style, occasion,
                                  weather, description, render_prompt, tags, scan_id, original_path)
        VALUES (%(user_id)s, %(name)s, %(type)s, %(color)s, %(color_hex)s, %(size)s, %(brand)s, %(event)s,
                %(style)s, %(occasion)s, %(weather)s, %(description)s, %(render_prompt)s, %(tags)s, %(scan_id)s, %(original)s)
        RETURNING {COLUMNS}
        """,
        {
            **fields,
            "user_id": user_id,
            "size": size,
            "tags": Jsonb(fields["tags"]),
            "scan_id": scan_id,
            "original": original,
        },
    ).fetchone()
    assert row  # noqa: S101
    return row


def _run_preview(job: Job) -> Finish:
    with transaction() as conn:
        row = conn.execute("SELECT original_path, type FROM closet_items WHERE id = %s", (job.subject_id,)).fetchone()
    if not row:
        raise PermanentError("The garment was removed.")
    photo = Image.open(io.BytesIO(get_storage().get(row["original_path"])))
    job.stage("Load original photo")
    model, garment = get_image_model("garment"), GarmentAnalysis(**job.payload["analysis"])
    drawn = model.render_garment(photo, garment)
    job.stage(f"Draw {garment.name.lower()}", model.name)
    cut = matting.fit_canvas(matting.cut_out(drawn), *CARD)
    job.stage("Remove background")
    embedding, formality = vectorise(cut, row["type"])
    job.stage("Place in style space", "FashionCLIP")
    key = f"{job.user_id}/closet/{job.subject_id}.png"
    get_storage().put(key, to_png(cut))
    job.stage("Store image")

    def finish(conn: Conn) -> None:
        conn.execute(
            "UPDATE closet_items SET image_path = %s, preview_status = 'Completed', embedding = %s, formality = %s "
            "WHERE id = %s",
            (key, embedding, formality, job.subject_id),
        )

    return finish


def _preview_failed(conn: Conn, job: Job, message: str) -> None:
    """The scan is refunded only when no garment of the photo made it."""
    conn.execute("SELECT 1 FROM users WHERE id = %s FOR UPDATE", (job.user_id,))  # sibling jobs take turns
    conn.execute("UPDATE closet_items SET preview_status = 'Failed' WHERE id = %s", (job.subject_id,))
    siblings = conn.execute(
        "SELECT 1 FROM closet_items WHERE scan_id = %s AND preview_status <> 'Failed' LIMIT 1",
        (job.payload["scan_id"],),
    ).fetchone()
    if not siblings:
        refund(conn, job.user_id, "item_scan", job.payload["cycle"])


HANDLERS["garment_preview"] = Handler(_run_preview, _preview_failed)


def _search(
    user_id: int, filters: Filters, table: Literal["closet_items", "archive_closet_items"]
) -> list[dict[str, Any]]:
    where, params = ["user_id = %s"], [user_id]  # type: tuple[list[str], list[Any]]
    for name in ("type", "color", "size", "event", "style", "occasion", "weather", "is_favorite", "is_owned"):
        values = getattr(filters, name)
        if values:
            where.append(f"{name} = ANY(%s)")
            params.append(values)
    if filters.tags:
        where.append("tags @> %s")
        params.append(Jsonb(filters.tags))
    if filters.search:
        term = filters.search.replace("\\", r"\\").replace("%", r"\%").replace("_", r"\_")
        where.append("(name ILIKE %s OR description ILIKE %s OR brand ILIKE %s)")
        params += [f"%{term}%"] * 3
    with transaction() as conn:
        return conn.execute(
            f"SELECT {COLUMNS} FROM {table} WHERE {' AND '.join(where)} ORDER BY updated_at DESC, id DESC LIMIT %s OFFSET %s",
            (*params, filters.limit, filters.offset),
        ).fetchall()


@router.post("/fetch_closet", response_model=list[Item])
def fetch_closet(user_id: UserId, filters: Filters | None = None) -> list[dict[str, Any]]:
    return _search(user_id, filters or Filters(), "closet_items")


@router.post("/fetch_archive_closet", response_model=list[Item])
def fetch_archive(user_id: UserId, filters: Filters | None = None) -> list[dict[str, Any]]:
    return _search(user_id, filters or Filters(), "archive_closet_items")


@router.get("/get_user_categories")
def categories(user_id: UserId) -> list[dict[str, Any]]:
    with transaction() as conn:
        return conn.execute(
            "SELECT type, count(*) AS items FROM closet_items WHERE user_id = %s GROUP BY type ORDER BY items DESC, type",
            (user_id,),
        ).fetchall()


@router.patch("/modify_item/{item_id}", response_model=Item)
def modify_item(item_id: int, body: ItemUpdate, user_id: UserId) -> dict[str, Any]:
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(400, "Nothing to save.")
    if any(changes.get(k, "") is None for k in ("name", "type", "is_favorite", "is_owned")):
        raise HTTPException(422, "name, type, is_favorite and is_owned cannot be empty.")
    with transaction() as conn:
        row = conn.execute(
            f"UPDATE closet_items SET {', '.join(f'{c} = %s' for c in changes)} WHERE id = %s AND user_id = %s "
            f"RETURNING {COLUMNS}",
            (*changes.values(), item_id, user_id),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Garment not found.")
    return row


@router.get("/get_item_image/{item_id}")
def item_image(item_id: int, user_id: UserId, original: bool = False) -> Response:
    column = "original_path" if original else "image_path"
    with transaction() as conn:
        row = conn.execute(
            f"SELECT {column} AS path FROM closet_items WHERE id = %(id)s AND user_id = %(user)s UNION ALL "
            f"SELECT {column} FROM archive_closet_items WHERE id = %(id)s AND user_id = %(user)s",
            {"id": item_id, "user": user_id},
        ).fetchone()
    if not row or not row["path"]:
        raise HTTPException(404, "No picture yet.")
    return image_response(row["path"])


def _get(conn: Conn, table: str, item_id: int) -> dict[str, Any]:
    row = conn.execute(f"SELECT {COLUMNS} FROM {table} WHERE id = %s", (item_id,)).fetchone()
    assert row  # noqa: S101
    return row


@router.post("/{item_id}/archive", response_model=Item)
def archive_item(item_id: int, user_id: UserId) -> dict[str, Any]:
    with transaction() as conn:
        if not move_row(conn, "closet_items", "archive_closet_items", "id = %s AND user_id = %s", (item_id, user_id)):
            raise HTTPException(404, "Garment not found.")
        return _get(conn, "archive_closet_items", item_id)


@router.post("/{item_id}/restore", response_model=Item)
def restore_item(item_id: int, user_id: UserId) -> dict[str, Any]:
    with transaction() as conn:
        if not move_row(conn, "archive_closet_items", "closet_items", "id = %s AND user_id = %s", (item_id, user_id)):
            raise HTTPException(404, "Garment not found in the archive.")
        return _get(conn, "closet_items", item_id)


@router.get("/{item_id}/similar", response_model=list[Item])
def similar_items(item_id: int, user_id: UserId, limit: int = 6) -> list[dict[str, Any]]:
    """Garments that look alike, by the distance between their vectors. Computed in SQL: a closet is small."""
    with transaction() as conn:
        return conn.execute(
            f"""
            SELECT {", ".join(f"c.{x.strip()}" for x in COLUMNS.split(","))} FROM closet_items c
            JOIN closet_items me ON me.id = %s AND me.user_id = c.user_id
            CROSS JOIN LATERAL (SELECT sum(a * b) AS likeness FROM unnest(c.embedding, me.embedding) AS v (a, b)) s
            WHERE c.user_id = %s AND c.id <> me.id AND c.embedding IS NOT NULL AND me.embedding IS NOT NULL
            ORDER BY s.likeness DESC LIMIT %s
            """,
            (item_id, user_id, min(max(limit, 1), 20)),
        ).fetchall()


@router.post("/event_schedule", response_model=EventOut, status_code=201)
def schedule_event(body: EventIn, user_id: UserId) -> dict[str, Any]:
    with transaction() as conn:
        row = conn.execute(
            """
            INSERT INTO closet_events (user_id, name, date, time, occasion, location, description)
            VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id, name, date, time, occasion, location, description
            """,
            (user_id, body.name, body.date, body.time, body.occasion, body.location, body.description),
        ).fetchone()
    assert row  # noqa: S101
    return row


@router.get("/events", response_model=list[EventOut])
def upcoming_events(user_id: UserId) -> list[dict[str, Any]]:
    with transaction() as conn:
        return conn.execute(
            "SELECT id, name, date, time, occasion, location, description FROM closet_events "
            "WHERE user_id = %s AND date >= CURRENT_DATE ORDER BY date, time LIMIT 50",
            (user_id,),
        ).fetchall()
