"""Operations dashboard API: role-based access, user management, quotas and product analytics."""

from collections.abc import Callable
from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ..db import Conn, transaction
from ..security import issue_access_token, read_access_token, verify_password

router = APIRouter(prefix="/admin", tags=["admin"])
admin_scheme = OAuth2PasswordBearer(tokenUrl="admin/token", scheme_name="Admin")


class Limits(BaseModel):
    plan: str | None = None
    item_scan_limit: int | None = Field(None, ge=0, le=100_000)
    try_on_limit: int | None = Field(None, ge=0, le=100_000)


@router.post("/token")
def sign_in(form: Annotated[OAuth2PasswordRequestForm, Depends()]) -> dict[str, str]:
    with transaction() as conn:
        row = conn.execute(
            "SELECT id, password_hash FROM admin_users WHERE email = %s AND is_active", (form.username,)
        ).fetchone()
    if not verify_password(form.password, row["password_hash"] if row else None):
        raise HTTPException(401, "The email or password is wrong.")
    assert row  # noqa: S101
    return {"access_token": issue_access_token(row["id"], "admin"), "token_type": "bearer"}


def require(permission: str) -> Callable[..., int]:
    """Checks the permission in the database on every request, so a revoked role stops working at once."""

    def check(token: Annotated[str, Depends(admin_scheme)]) -> int:
        claims = read_access_token(token, "admin")
        with transaction() as conn:
            row = conn.execute(
                """
                SELECT a.id, EXISTS (SELECT 1 FROM role_permissions p
                                     WHERE p.role_name = a.role_name AND p.perm_code = %s) AS allowed
                FROM admin_users a WHERE a.id = %s AND a.is_active
                """,
                (permission, claims["sub"]),
            ).fetchone()
        if not row:
            raise HTTPException(401, "Sign in again.")
        if not row["allowed"]:
            raise HTTPException(403, f"Your role does not include {permission}.")
        return row["id"]

    return check


def audit(conn: Conn, admin_id: int, action: str, target: str, detail: dict[str, Any]) -> None:
    conn.execute(
        "INSERT INTO admin_audit_log (admin_id, action, target, detail) VALUES (%s, %s, %s, %s)",
        (admin_id, action, target, Jsonb(detail)),
    )


# --- Users and quotas ------------------------------------------------------------------------------


@router.get("/users")
def list_users(
    _: Annotated[int, Depends(require("VIEW_USERS"))],
    search: str = "",
    limit_reached: bool = False,
    page: Annotated[int, Query(ge=1)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    """One query, one round trip: the page and the total come back together. No hashes, no tokens."""
    term = search.replace("\\", r"\\").replace("%", r"\%").replace("_", r"\_")
    with transaction() as conn:
        rows = conn.execute(
            """
            SELECT u.id, u.email, u.username, u.is_verified, u.created_at, s.tier_name AS plan,
                   COALESCE(l.item_scan_used, 0) AS item_scan_used,
                   COALESCE(l.item_scan_limit, t.item_scan_limit) AS item_scan_limit,
                   COALESCE(l.try_on_used, 0) AS try_on_used,
                   COALESCE(l.try_on_limit, t.try_on_limit) AS try_on_limit,
                   count(*) OVER () AS total
            FROM users u
            LEFT JOIN LATERAL (SELECT tier_name FROM user_subscriptions WHERE user_id = u.id
                               AND effective_from <= CURRENT_DATE
                               ORDER BY effective_from DESC LIMIT 1) s ON true
            LEFT JOIN plan_tiers t ON t.name = s.tier_name
            LEFT JOIN user_limits l ON l.user_id = u.id AND l.cycle_start = date_trunc('month', now())::date
            WHERE (%(term)s = '' OR u.email::text ILIKE %(like)s OR u.username::text ILIKE %(like)s)
              AND (NOT %(reached)s OR l.item_scan_used >= l.item_scan_limit OR l.try_on_used >= l.try_on_limit)
            ORDER BY u.id LIMIT %(per_page)s OFFSET %(offset)s
            """,
            {
                "term": term,
                "like": f"%{term}%",
                "reached": limit_reached,
                "per_page": per_page,
                "offset": (page - 1) * per_page,
            },
        ).fetchall()
    total = rows[0]["total"] if rows else 0
    for row in rows:
        del row["total"]
    return {"total": total, "page": page, "rows": rows}


@router.post("/users/{user_id}/limits")
def update_limits(
    user_id: int, body: Limits, admin_id: Annotated[int, Depends(require("WRITE_LIMITS"))]
) -> dict[str, Any]:
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(400, "Nothing to change.")
    with transaction() as conn:
        if not conn.execute("SELECT 1 FROM users WHERE id = %s", (user_id,)).fetchone():
            raise HTTPException(404, "User not found.")
        conn.execute("SELECT open_cycle(%s)", (user_id,))
        if body.plan:
            tier = conn.execute("SELECT * FROM plan_tiers WHERE name = %s", (body.plan,)).fetchone()
            if not tier:
                raise HTTPException(422, "Unknown plan.")
            conn.execute(
                "INSERT INTO user_subscriptions (user_id, tier_name) VALUES (%s, %s) "
                "ON CONFLICT (user_id, effective_from) DO UPDATE SET tier_name = EXCLUDED.tier_name",
                (user_id, body.plan),
            )
            changes = {k: tier[k] for k in ("item_scan_limit", "try_on_limit")} | changes
        row = conn.execute(
            """
            UPDATE user_limits SET item_scan_limit = COALESCE(%s, item_scan_limit),
                                   try_on_limit = COALESCE(%s, try_on_limit)
            WHERE user_id = %s AND cycle_start = date_trunc('month', now())::date
            RETURNING item_scan_used, item_scan_limit, try_on_used, try_on_limit
            """,
            (changes.get("item_scan_limit"), changes.get("try_on_limit"), user_id),
        ).fetchone()
        audit(conn, admin_id, "update_limits", f"user:{user_id}", body.model_dump(exclude_none=True))
    assert row  # noqa: S101
    return row


# --- Roles -----------------------------------------------------------------------------------------


@router.get("/roles")
def roles(_: Annotated[int, Depends(require("MANAGE_ROLES"))]) -> list[dict[str, Any]]:
    with transaction() as conn:
        return conn.execute(
            """
            SELECT r.name, COALESCE(array_agg(p.perm_code ORDER BY p.perm_code)
                                    FILTER (WHERE p.perm_code IS NOT NULL), '{}') AS permissions
            FROM dashboard_roles r LEFT JOIN role_permissions p ON p.role_name = r.name
            GROUP BY r.name ORDER BY r.name
            """
        ).fetchall()


@router.put("/roles/{name}/permissions")
def set_permissions(
    name: str, permissions: list[str], admin_id: Annotated[int, Depends(require("MANAGE_ROLES"))]
) -> dict[str, Any]:
    if name == "Super Admin":
        raise HTTPException(409, "The Super Admin always has every permission.")
    with transaction() as conn:
        if not conn.execute("SELECT 1 FROM dashboard_roles WHERE name = %s FOR UPDATE", (name,)).fetchone():
            raise HTTPException(404, "Role not found.")
        known = conn.execute(
            "SELECT count(*) AS n FROM dashboard_permissions WHERE code = ANY(%s)", (permissions,)
        ).fetchone()
        if not known or known["n"] != len(set(permissions)):
            raise HTTPException(422, "Unknown permission.")
        conn.execute("DELETE FROM role_permissions WHERE role_name = %s", (name,))
        conn.execute(
            "INSERT INTO role_permissions SELECT %s, code FROM dashboard_permissions WHERE code = ANY(%s)",
            (name, permissions),
        )
        audit(conn, admin_id, "set_permissions", f"role:{name}", {"permissions": permissions})
    return {"name": name, "permissions": sorted(set(permissions))}


# --- Analytics -------------------------------------------------------------------------------------

DAILY = """
WITH days AS (
    SELECT generate_series(%(start)s::date, %(end)s::date, '1 day')::date AS day
), signups AS (
    SELECT created_at::date AS day, count(*) AS n FROM users
    WHERE created_at >= %(start)s::date AND created_at < %(end)s::date + 1 GROUP BY 1
), activity AS (
    SELECT at::date AS day, count(DISTINCT user_id) AS active,
           count(*) FILTER (WHERE feature = 'items')    AS items,
           count(*) FILTER (WHERE feature = 'try_ons')  AS try_ons,
           count(*) FILTER (WHERE feature = 'messages') AS messages
    FROM user_activity WHERE at >= %(start)s::date AND at < %(end)s::date + 1 GROUP BY 1
)
SELECT day, COALESCE(s.n, 0) AS signups, COALESCE(a.active, 0) AS active, COALESCE(a.items, 0) AS items,
       COALESCE(a.try_ons, 0) AS try_ons, COALESCE(a.messages, 0) AS messages
FROM days LEFT JOIN signups s USING (day) LEFT JOIN activity a USING (day) ORDER BY day
"""

# Of the users who joined in a week, the share active again N weeks later. A week that has not
# finished yet is NULL, not zero, so young cohorts do not look like bad ones.
RETENTION = """
WITH cohorts AS (
    SELECT id AS user_id, date_trunc('week', created_at)::date AS cohort FROM users
    WHERE created_at >= date_trunc('week', now()) - make_interval(weeks => %(weeks)s)
), active AS (
    SELECT DISTINCT c.cohort, c.user_id, (date_trunc('week', a.at)::date - c.cohort) / 7 AS week
    FROM cohorts c JOIN user_activity a USING (user_id)
), sizes AS (
    SELECT cohort, count(*) AS size FROM cohorts GROUP BY cohort
)
SELECT s.cohort, s.size,
       array_agg(CASE WHEN s.cohort + 7 * (w + 1) <= CURRENT_DATE
                      THEN round(100.0 * (SELECT count(*) FROM active a WHERE a.cohort = s.cohort AND a.week = w) / s.size)::int
                 END ORDER BY w) AS retained_pct
FROM sizes s CROSS JOIN generate_series(0, 5) AS w
GROUP BY s.cohort, s.size ORDER BY s.cohort DESC
"""

PIPELINE = """
SELECT kind, count(*) AS jobs,
       count(*) FILTER (WHERE status = 'failed') AS failed,
       count(*) FILTER (WHERE attempts > 1) AS retried,
       round(percentile_cont(0.5)  WITHIN GROUP (ORDER BY ms))::int AS p50_ms,
       round(percentile_cont(0.95) WITHIN GROUP (ORDER BY ms))::int AS p95_ms
FROM (SELECT *, EXTRACT(EPOCH FROM finished_at - created_at) * 1000 AS ms FROM jobs
      WHERE created_at > now() - interval '30 days') j
GROUP BY kind ORDER BY kind
"""


@router.get("/analytics")
def analytics(
    _: Annotated[int, Depends(require("VIEW_ANALYTICS"))],
    start: date | None = None,
    end: date | None = None,
    weeks: Annotated[int, Query(ge=1, le=26)] = 8,
) -> dict[str, Any]:
    end = end or date.today()
    start = start or end - timedelta(days=55)
    if not 0 <= (end - start).days <= 366:
        raise HTTPException(422, "Choose a range of at most one year.")
    with transaction() as conn:
        return {
            "daily": conn.execute(DAILY, {"start": start, "end": end}).fetchall(),
            "retention": conn.execute(RETENTION, {"weeks": weeks}).fetchall(),
            "pipeline": conn.execute(PIPELINE).fetchall(),
            "plans": conn.execute(
                """
                SELECT tier_name AS plan, count(*) AS users FROM (
                    SELECT DISTINCT ON (user_id) user_id, tier_name FROM user_subscriptions
                    WHERE effective_from <= CURRENT_DATE ORDER BY user_id, effective_from DESC
                ) latest GROUP BY 1 ORDER BY 2 DESC
                """
            ).fetchall(),
        }
