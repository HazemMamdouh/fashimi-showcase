"""FIA, the stylist: chat with memory, persona, recommendations and trends."""

import hashlib
import json
import logging
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ..ai.base import OutfitRequest, ProviderError
from ..ai.factory import get_stylist
from ..db import Conn, transaction
from ..jobs import HANDLERS, Finish, Handler, Job, enqueue
from ..security import UserId
from .avatar import NO_OUTFIT, load_closet, suggest_outfits

log = logging.getLogger(__name__)
router = APIRouter(prefix="/persona", tags=["persona"])
Mode = Literal["default", "find_look", "scan_size", "surprise_me", "shop_trends"]
MEMORY = 12  # messages sent along with a new one


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: UUID | None = None
    mode: Mode | None = None


class ChatOut(BaseModel):
    session_id: UUID
    title: str
    reply: str
    item_ids: list[int] = Field(default_factory=list, description="The suggested outfit, ready for a try-on")
    recommendation_id: int | None = None


class Recommendation(BaseModel):
    id: int
    trigger_type: str
    request: dict[str, Any]
    status: str
    item_ids: list[int]
    rationale: str | None
    breakdown: dict[str, float]
    created_at: datetime


RECOMMENDATION_FIELDS = "id, trigger_type, request, status, item_ids, rationale, breakdown, created_at"


def _profile(conn: Conn, user_id: int) -> dict[str, Any]:
    return conn.execute("SELECT * FROM user_personal_information WHERE user_id = %s", (user_id,)).fetchone() or {}


# --- Sessions --------------------------------------------------------------------------------------


def _open_session(conn: Conn, user_id: int, session_id: UUID | None, mode: Mode | None) -> dict[str, Any]:
    """Continues the given session, else the active one, else starts a new one."""
    conn.execute("SELECT 1 FROM users WHERE id = %s FOR UPDATE", (user_id,))
    if session_id:
        row = conn.execute(
            "SELECT id FROM chat_sessions WHERE id = %s AND user_id = %s", (session_id, user_id)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Conversation not found.")
        conn.execute(
            "UPDATE chat_sessions SET is_active = false WHERE user_id = %s AND is_active AND id <> %s",
            (user_id, session_id),
        )
    else:
        row = conn.execute("SELECT id FROM chat_sessions WHERE user_id = %s AND is_active", (user_id,)).fetchone()
        if not row:
            return _new_session(conn, user_id, mode or "default")
    found = conn.execute(
        "UPDATE chat_sessions SET is_active = true, mode = COALESCE(%s, mode), updated_at = now() "
        "WHERE id = %s RETURNING id, title, mode",
        (mode, row["id"]),
    ).fetchone()
    assert found  # noqa: S101
    return found


def _new_session(conn: Conn, user_id: int, mode: Mode) -> dict[str, Any]:
    conn.execute("UPDATE chat_sessions SET is_active = false WHERE user_id = %s AND is_active", (user_id,))
    row = conn.execute(
        "INSERT INTO chat_sessions (user_id, mode) VALUES (%s, %s) RETURNING id, title, mode", (user_id, mode)
    ).fetchone()
    assert row  # noqa: S101
    return row


@router.post("/chat/session/start", status_code=201)
def start_session(user_id: UserId, mode: Mode = "default") -> dict[str, Any]:
    with transaction() as conn:
        conn.execute("SELECT 1 FROM users WHERE id = %s FOR UPDATE", (user_id,))
        return _new_session(conn, user_id, mode)


@router.get("/chat/session/list")
def list_sessions(user_id: UserId) -> list[dict[str, Any]]:
    with transaction() as conn:
        return conn.execute(
            """
            SELECT s.id, s.title, s.mode, s.is_active, s.updated_at, count(m.id) AS messages
            FROM chat_sessions s LEFT JOIN chat_messages m ON m.session_id = s.id
            WHERE s.user_id = %s GROUP BY s.id ORDER BY s.updated_at DESC LIMIT 50
            """,
            (user_id,),
        ).fetchall()


@router.get("/chat/history")
def history(
    user_id: UserId, session_id: UUID | None = None, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> list[dict[str, Any]]:
    """The latest messages, oldest first."""
    with transaction() as conn:
        return conn.execute(
            """
            SELECT * FROM (
                SELECT m.id, m.role, m.content, m.meta, m.created_at FROM chat_messages m
                JOIN chat_sessions s ON s.id = m.session_id
                WHERE m.user_id = %(user)s
                  AND CASE WHEN %(session)s::uuid IS NULL THEN s.is_active ELSE s.id = %(session)s::uuid END
                ORDER BY m.id DESC LIMIT %(limit)s
            ) latest ORDER BY id
            """,
            {"user": user_id, "session": session_id, "limit": limit},
        ).fetchall()


# --- Chat ------------------------------------------------------------------------------------------


@router.post("/chat", response_model=ChatOut)
def chat(body: ChatIn, user_id: UserId) -> dict[str, Any]:
    """The database is the only memory: any provider can answer the next message of any conversation."""
    stylist = get_stylist()
    with transaction() as conn:
        session = _open_session(conn, user_id, body.session_id, body.mode)
        past = conn.execute(
            "SELECT role, content FROM chat_messages WHERE session_id = %s ORDER BY id DESC LIMIT %s",
            (session["id"], MEMORY),
        ).fetchall()[::-1]
        conn.execute(
            "INSERT INTO chat_messages (session_id, user_id, role, content) VALUES (%s, %s, 'user', %s)",
            (session["id"], user_id, body.message),
        )
        profile = _profile(conn, user_id)
        closet = load_closet(conn, user_id)
        persona = conn.execute("SELECT persona FROM persona_information WHERE user_id = %s", (user_id,)).fetchone()
        trends = (
            conn.execute("SELECT title, summary FROM fashion_trends ORDER BY as_of_date DESC LIMIT 6").fetchall()
            if session["mode"] == "shop_trends"
            else []
        )
    context = {
        "profile": {
            k: profile.get(k)
            for k in (
                "gender",
                "country",
                "size_system",
                "top_size",
                "jacket_size",
                "bottom_size",
                "style_preferences",
                "fits",
            )
        },
        "persona": persona["persona"] if persona else None,
        "closet": [{k: v for k, v in i.items() if k != "embedding"} for i in closet],
        "trends": trends,
    }
    try:
        answer = stylist.chat(context, past, body.message, session["mode"])
    except ProviderError as exc:
        log.warning("chat failed: %s", exc)
        raise HTTPException(502, "FIA cannot answer right now. Try again in a moment.") from exc

    reply, item_ids, recommendation_id = answer.reply, [], None
    if answer.wants_outfit:
        # The language model understood the question. The recommender answers it, and the model only words it.
        request = answer.outfit_request or OutfitRequest()
        with transaction() as conn:
            saved = _recommend(conn, user_id, "chat_trigger", request)
        if saved is None:
            reply = NO_OUTFIT
        else:
            recommendation_id, item_ids = saved["id"], saved["item_ids"]
            shown = [
                {k: i[k] for k in ("name", "type", "color", "style", "description")}
                for i in closet
                if i["id"] in item_ids
            ]
            try:
                reply = stylist.present_outfit(body.message, shown, saved["rationale"]) or saved["rationale"]
            except ProviderError as exc:
                log.warning("wording failed, using the recommender's own: %s", exc)
                reply = saved["rationale"]
    with transaction() as conn:
        title = session["title"]
        if title == "New chat" and answer.title:
            title = answer.title
            conn.execute("UPDATE chat_sessions SET title = %s WHERE id = %s", (title, session["id"]))
        meta = {"provider": stylist.name, "recommendation_id": recommendation_id, "item_ids": item_ids}
        conn.execute(
            "INSERT INTO chat_messages (session_id, user_id, role, content, meta) VALUES (%s, %s, 'assistant', %s, %s)",
            (session["id"], user_id, reply, Jsonb(meta)),
        )
        enqueue(conn, "persona", user_id, user_id)
    return {
        "session_id": session["id"],
        "title": title,
        "reply": reply,
        "item_ids": item_ids,
        "recommendation_id": recommendation_id,
    }


# --- Recommendations -------------------------------------------------------------------------------


def _recommend(conn: Conn, user_id: int, trigger: str, request: OutfitRequest) -> dict[str, Any] | None:
    found = suggest_outfits(conn, user_id, request, limit=1)
    if not found:
        return None
    best = found[0]
    return conn.execute(
        f"""
        INSERT INTO recommendations (user_id, trigger_type, request, status, item_ids, rationale, breakdown)
        VALUES (%s, %s, %s, 'Completed', %s, %s, %s) RETURNING {RECOMMENDATION_FIELDS}
        """,
        (user_id, trigger, Jsonb(request.model_dump()), best.item_ids, best.rationale, Jsonb(best.breakdown)),
    ).fetchone()


class Option(BaseModel):
    item_ids: list[int]
    score: float
    breakdown: dict[str, float]
    rationale: str


@router.post("/recommendations/options", response_model=list[Option])
def outfit_options(body: OutfitRequest, user_id: UserId) -> list[dict[str, Any]]:
    """Three different outfits for one request, best first, with the score of every signal."""
    with transaction() as conn:
        found = suggest_outfits(conn, user_id, body, limit=3)
    return [
        {"item_ids": s.item_ids, "score": s.score, "breakdown": s.breakdown, "rationale": s.rationale} for s in found
    ]


@router.post("/recommendations/event_trigger", response_model=Recommendation, status_code=201)
def recommend_for_event(body: OutfitRequest, user_id: UserId) -> dict[str, Any]:
    with transaction() as conn:
        saved = _recommend(conn, user_id, "manual_trigger", body)
    if saved is None:
        raise HTTPException(422, NO_OUTFIT)
    return saved


@router.get("/recommendations/fetch", response_model=list[Recommendation])
def latest_recommendations(user_id: UserId) -> list[dict[str, Any]]:
    with transaction() as conn:
        return conn.execute(
            f"SELECT {RECOMMENDATION_FIELDS} FROM recommendations WHERE user_id = %s ORDER BY id DESC LIMIT 20",
            (user_id,),
        ).fetchall()


@router.get("/recommendations/{recommendation_id}", response_model=Recommendation)
def get_recommendation(recommendation_id: int, user_id: UserId) -> dict[str, Any]:
    with transaction() as conn:
        row = conn.execute(
            f"SELECT {RECOMMENDATION_FIELDS} FROM recommendations WHERE id = %s AND user_id = %s",
            (recommendation_id, user_id),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Recommendation not found.")
    return row


# --- Persona ---------------------------------------------------------------------------------------


def refresh_persona(user_id: int) -> dict[str, Any]:
    """Rebuilds the persona only when the closet, the preferences or the conversation changed."""
    with transaction() as conn:
        profile, closet = _profile(conn, user_id), load_closet(conn, user_id)
        said = [
            r["content"]
            for r in conn.execute(
                "SELECT content FROM chat_messages WHERE user_id = %s AND role = 'user' ORDER BY id DESC LIMIT 30",
                (user_id,),
            )
        ]
        stored = conn.execute(
            "SELECT persona, source_hash, updated_at FROM persona_information WHERE user_id = %s", (user_id,)
        ).fetchone()
    stylist = get_stylist()
    inputs = {
        "model": stylist.name,
        "preferences": [
            profile.get(k) for k in ("style_preferences", "fits", "top_size", "jacket_size", "bottom_size")
        ],
        "closet": [[i["id"], i["name"], i["type"], i["color"], i["style"]] for i in closet],
        "said": said,
    }
    source_hash = hashlib.sha256(json.dumps(inputs, sort_keys=True, default=str).encode()).hexdigest()
    if stored and stored["source_hash"] == source_hash:
        return {"persona": stored["persona"], "updated_at": stored["updated_at"], "refreshed": False}
    persona = stylist.build_persona(profile, closet, said).model_dump()
    with transaction() as conn:
        conn.execute(
            """
            INSERT INTO persona_information (user_id, persona, source_hash) VALUES (%s, %s, %s)
            ON CONFLICT (user_id) DO UPDATE
                SET persona = EXCLUDED.persona, source_hash = EXCLUDED.source_hash, updated_at = now()
            """,
            (user_id, Jsonb(persona), source_hash),
        )
    return {"persona": persona, "updated_at": datetime.now(UTC), "refreshed": True}


def _run_persona(job: Job) -> Finish:
    result = refresh_persona(job.user_id)
    job.stage("Update style persona" if result["refreshed"] else "Persona is up to date", get_stylist().name)
    return lambda conn: None


HANDLERS["persona"] = Handler(_run_persona, lambda conn, job, message: None)


@router.get("/get_persona")
def get_persona(user_id: UserId) -> dict[str, Any]:
    try:
        return refresh_persona(user_id)
    except ProviderError as exc:
        raise HTTPException(502, "Your style persona is not available right now.") from exc


# --- Trends ----------------------------------------------------------------------------------------


def refresh_trends(region: str, season: str) -> int:
    """Shared by all users, so it is an operator task (`fashimi trends`) and not a public endpoint."""
    found = get_stylist().trends(region, season)
    with transaction() as conn:
        for trend in found:
            conn.execute(
                """
                INSERT INTO fashion_trends (title, summary, tags, region, season) VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (title, region, season) DO UPDATE
                    SET summary = EXCLUDED.summary, tags = EXCLUDED.tags, as_of_date = now()
                """,
                (trend.title, trend.summary, Jsonb(trend.tags), region, season),
            )
    return len(found)


@router.get("/trends/fetch")
def trends(user_id: UserId, limit: Annotated[int, Query(ge=1, le=50)] = 12) -> list[dict[str, Any]]:
    with transaction() as conn:
        return conn.execute(
            "SELECT title, summary, tags, region, season, as_of_date FROM fashion_trends "
            "ORDER BY as_of_date DESC, id DESC LIMIT %s",
            (limit,),
        ).fetchall()
