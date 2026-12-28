"""Invented activity for the operations dashboard, and an admin to look at it. No photos, no real people."""

import random
from datetime import UTC, datetime, timedelta

from ..config import get_settings
from ..db import Conn, transaction
from ..security import hash_password

ADMIN = ("admin@example.com", "dashboard-2026")


def seed() -> str:
    if get_settings().env != "local":
        raise SystemExit("The demo admin has a public password. Seeding is only allowed with FASHIMI_ENV=local.")
    with transaction() as conn:
        # Serialises two processes that start at the same time.
        conn.execute("SELECT pg_advisory_xact_lock(7301994)")
        if conn.execute("SELECT 1 FROM users WHERE email = 'sample000@example.com'").fetchone():
            return "Demo data is already there"
        conn.execute(
            "INSERT INTO admin_users (email, password_hash, role_name) VALUES (%s, %s, 'Super Admin') ON CONFLICT DO NOTHING",
            (ADMIN[0], hash_password(ADMIN[1])),
        )
        _past_activity(conn)
    return f"Dashboard {ADMIN[0]} / {ADMIN[1]}"


def _past_activity(conn: Conn) -> None:
    """Invented users with a realistic drop-off, so the dashboard has something to show. Seeded, so repeatable."""
    rng = random.Random(7)
    now = datetime.now(UTC)
    no_login = "!"  # not a bcrypt hash: nobody can sign in to these
    for n in range(260):
        age = 56 * (1 - rng.random() ** 0.72)
        joined = now - timedelta(days=age, hours=rng.random() * 3)
        row = conn.execute(
            "INSERT INTO users (email, username, password_hash, is_verified, created_at) VALUES (%s, %s, %s, true, %s) "
            "RETURNING id",
            (f"sample{n:03d}@example.com", f"sample_{n:03d}", no_login, joined),
        ).fetchone()
        assert row
        user_id = row["id"]
        if (tier := rng.choices(["basic", "plus", "pro"], [80, 15, 5])[0]) != "basic":
            conn.execute("UPDATE user_subscriptions SET tier_name = %s WHERE user_id = %s", (tier, user_id))
        session = conn.execute("INSERT INTO chat_sessions (user_id) VALUES (%s) RETURNING id", (user_id,)).fetchone()
        assert session
        loyalty = rng.betavariate(1.6, 2.4)
        items, looks, messages = [], [], []
        for day in range(int(age) + 1):
            if rng.random() > loyalty * (0.9 if day == 0 else 0.42 * 0.957**day):
                continue
            at = min(joined + timedelta(days=day, minutes=rng.randint(1, 600)), now)
            items += [(user_id, "Sample", "top", "x", at)] * rng.choice([0, 1, 1, 2, 3])
            looks += [(user_id, "avatar", "Sample", "Completed", "x", at)] * rng.choice([0, 0, 1, 1, 2])
            messages += [(session["id"], user_id, "user", "Sample", at)] * rng.choice([0, 0, 1, 2, 4])
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO archive_closet_items (id, user_id, name, type, original_path, created_at) "
                "VALUES (-nextval('closet_items_id_seq'), %s, %s, %s, %s, %s)", items,
            )  # fmt: skip
            cur.executemany(
                "INSERT INTO archive_try_ons (try_on_id, user_id, kind, name, status, try_on_path, created_at) "
                "VALUES (-nextval('user_try_ons_try_on_id_seq'), %s, %s, %s, %s, %s, %s)", looks,
            )  # fmt: skip
            cur.executemany(
                "INSERT INTO chat_messages (session_id, user_id, role, content, created_at) VALUES (%s, %s, %s, %s, %s)",
                messages,
            )
        scans, renders = (sum(1 for x in rows if x[-1].month == now.month) for rows in (items, looks))
        if scans or renders:
            conn.execute("SELECT open_cycle(%s)", (user_id,))
            conn.execute(
                "UPDATE user_limits SET item_scan_used = LEAST(%s, item_scan_limit), try_on_used = LEAST(%s, try_on_limit) "
                "WHERE user_id = %s",
                (scans, renders, user_id),
            )
