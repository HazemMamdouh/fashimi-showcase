from datetime import date

from .conftest import work


def test_chat_remembers_and_recommends(person):
    ids = person.ready("shirt", "chinos", "blazer")
    hello = person.call("POST", "/persona/chat", json={"message": "Hello!"})
    assert hello["recommendation_id"] is None
    answer = person.call(
        "POST", "/persona/chat", json={"message": "What should I wear to the office? It is 10 degrees"}
    )
    assert answer["session_id"] == hello["session_id"]
    assert answer["reply"].startswith("Wear ")
    work()
    found = person.call("GET", f"/persona/recommendations/{answer['recommendation_id']}")
    assert found["status"] == "Completed"
    assert set(found["item_ids"]) == set(ids)
    assert found["request"]["occasion"] == "Work / Office"
    assert [m["role"] for m in person.call("GET", "/persona/chat/history")] == ["user", "assistant"] * 2


def test_sessions_are_private_and_only_one_is_active(person, other):
    first = person.call("POST", "/persona/chat/session/start")["id"]
    person.call("POST", "/persona/chat/session/start")
    assert [s["is_active"] for s in person.call("GET", "/persona/chat/session/list")].count(True) == 1
    other.call("POST", "/persona/chat", 404, json={"message": "hi", "session_id": first})
    assert other.call("GET", "/persona/chat/history", params={"session_id": first}) == []


def test_persona_is_rebuilt_only_when_something_changed(person):
    person.ready("tee")
    assert person.call("GET", "/persona/get_persona")["refreshed"]
    assert not person.call("GET", "/persona/get_persona")["refreshed"]
    person.scan("jeans")
    work()
    assert person.call("GET", "/persona/get_persona")["refreshed"]


def admin(client, sql, role):
    from fashimi.security import hash_password

    email = f"{role.split()[0].lower()}@example.com"
    sql(
        "INSERT INTO admin_users (email, password_hash, role_name) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
        email, hash_password("dashboard-2026"), role,
    )  # fmt: skip
    token = client.post("/admin/token", data={"username": email, "password": "dashboard-2026"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_roles_limit_what_an_admin_can_do(client, sql, person):
    viewer, boss = admin(client, sql, "Viewer"), admin(client, sql, "Super Admin")
    assert client.get("/admin/analytics", headers=viewer).status_code == 200
    assert client.get("/admin/users", headers=viewer).status_code == 403
    found = client.get("/admin/users", headers=boss, params={"search": person.email}).json()
    assert found["total"] == 1
    assert not {"password_hash", "token_version"} & set(found["rows"][0])
    url = f"/admin/users/{person.id}/limits"
    assert client.post(url, headers=viewer, json={"plan": "pro"}).status_code == 403
    assert client.post(url, headers=boss, json={"plan": "pro"}).json()["try_on_limit"] == 300
    assert person.call("GET", "/user/user_details")["usage"]["plan"] == "pro"
    assert sql("SELECT action FROM admin_audit_log WHERE target = %s", f"user:{person.id}") == [
        {"action": "update_limits"}
    ]
    # A permission granted now works at once, without a new token.
    assert client.put("/admin/roles/Viewer/permissions", headers=boss, json=["VIEW_USERS"]).status_code == 200
    assert client.get("/admin/users", headers=viewer).status_code == 200
    assert client.get("/admin/analytics", headers=viewer).status_code == 403


def test_retention_counts_people_not_events(client, sql, person, other):
    boss = admin(client, sql, "Super Admin")
    sql(
        "UPDATE users SET created_at = date_trunc('week', now()) - interval '21 days' WHERE id IN (%s, %s)",
        person.id,
        other.id,
    )
    session = person.call("POST", "/persona/chat/session/start")["id"]
    for _ in range(3):  # three messages by one of two people, in their second week
        sql(
            "INSERT INTO chat_messages (session_id, user_id, role, content, created_at) "
            "VALUES (%s, %s, 'user', 'x', date_trunc('week', now()) - interval '13 days')", session, person.id,
        )  # fmt: skip
    data = client.get("/admin/analytics", headers=boss).json()
    [cohort] = [c for c in data["retention"] if c["size"] == 2]
    assert cohort["retained_pct"][:3] == [0, 50, 0]
    assert cohort["retained_pct"][3:] == [None, None, None]  # these weeks are not over
    assert data["daily"][-1]["day"] == str(date.today())
