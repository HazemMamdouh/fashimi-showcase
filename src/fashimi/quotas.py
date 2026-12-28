"""Monthly quotas. The arithmetic lives in SQL (006_quotas.sql); this is a thin wrapper."""

from datetime import date
from typing import Literal, NamedTuple

from fastapi import HTTPException

from .db import Conn

Kind = Literal["item_scan", "try_on"]
LABEL = {"item_scan": "garment scans", "try_on": "renders"}


class Charge(NamedTuple):
    used: int
    limit: int
    cycle: date


def consume(conn: Conn, user_id: int, kind: Kind) -> Charge:
    row = conn.execute("SELECT * FROM consume_quota(%s, %s)", (user_id, kind)).fetchone()
    if row is None:
        raise HTTPException(429, f"You have used all your {LABEL[kind]} for this month.")
    return Charge(row["used"], row["quota"], row["cycle"])


def refund(conn: Conn, user_id: int, kind: Kind, cycle: str | date) -> None:
    conn.execute("SELECT refund_quota(%s, %s, %s::date)", (user_id, kind, str(cycle)))
