import pytest

from fashimi.config import Settings
from fashimi.services.users import purge_deleted_accounts


def test_sign_in_needs_a_confirmed_email(client):
    body = {"email": "early@example.com", "password": "blue-ladder-42"}
    assert client.post("/create-user", json=body).status_code == 201
    form = {"username": body["email"], "password": body["password"]}
    assert client.post("/token", data=form).status_code == 403
    link = client.get("/dev/mailbox", params={"email": body["email"]}).json()[0]["link"].split("8000")[1]
    assert client.get(link).status_code == 200
    assert client.get(link).status_code == 400  # single use
    assert client.post("/token", data=form).status_code == 200
    assert client.post("/create-user", json={**body, "email": "EARLY@example.com"}).status_code == 409


@pytest.mark.parametrize("name", ["admin_1", "Adm1n", "FASH1M1", "sup.port"])
def test_reserved_usernames_survive_disguise(client, name):
    r = client.post(
        "/create-user", json={"email": f"{name}@x.example.com", "password": "blue-ladder-42", "username": name}
    )
    assert r.status_code in (400, 422)


def test_changing_the_password_ends_other_sessions(person):
    change = {"current_password": person.password, "new_password": "green-ladder-43"}
    person.call("POST", "/user/change-password", json=change)
    person.call("GET", "/user/user_details", 401)
    person.sign_in("green-ladder-43")
    person.call("GET", "/user/user_details")


def test_reset_password_and_no_account_leak(person, client):
    known = client.post("/user/forgot-password", json={"email": person.email})
    unknown = client.post("/user/forgot-password", json={"email": "nobody@example.com"})
    assert (known.status_code, known.json()) == (unknown.status_code, unknown.json())
    token = person.last_link().split("token=")[1]
    form = {"token": token, "new_password": "short", "confirm_password": "short"}
    assert client.post("/user/reset-password", data=form).status_code == 400
    form |= {"new_password": "green-ladder-43", "confirm_password": "green-ladder-43"}
    assert client.post("/user/reset-password", data=form).status_code == 200
    assert client.post("/user/reset-password", data=form).status_code == 400
    person.sign_in("green-ladder-43")


def test_repeated_wrong_passwords_are_throttled(person, client):
    codes = [client.post("/token", data={"username": person.email, "password": "no"}).status_code for _ in range(9)]
    assert codes == [401] * 8 + [429]


def test_username_changes_every_14_days_at_most(person, sql):
    person.call("POST", "/user/change-username", json={"new_username": f"first_{person.id}"})
    assert (
        "14 days"
        in person.call("POST", "/user/change-username", 429, json={"new_username": f"next_{person.id}"})["detail"]
    )
    sql("UPDATE users SET last_username_changed_at = now() - interval '15 days' WHERE id = %s", person.id)
    person.call("POST", "/user/change-username", json={"new_username": f"next_{person.id}"})


def test_email_change_is_approved_from_the_old_address(person, client):
    new = f"moved_{person.id}@example.com"
    person.call("POST", "/user/change-email/request", json={"new_email": new})
    assert client.get(person.last_link()).status_code == 200
    assert person.call("GET", "/user/user_details")["email"] == new


def test_deletion_has_a_grace_period_then_removes_everything(person, client, sql):
    ask = {"password": person.password, "reasons": ["Other (please specify)"], "satisfaction": 3, "other_text": "x"}
    person.with_photo()
    person.call("POST", "/user/delete-account/request", json=ask)
    assert (
        client.post("/auth/recover-account", data={"token": person.last_link().split("token=")[1]}).status_code == 200
    )
    person.call("POST", "/user/delete-account/request", 409, json=ask)  # 30-day cooldown after a recovery
    sql("UPDATE users SET deletion_cooldown_until = NULL WHERE id = %s", person.id)
    person.call("POST", "/user/delete-account/request", json=ask)
    assert purge_deleted_accounts() == 0
    sql("UPDATE users SET deletion_effective_at = now() - interval '1 s' WHERE id = %s", person.id)
    from fashimi.storage import get_storage

    folder = get_storage().root / str(person.id)
    assert folder.exists()
    assert purge_deleted_accounts() == 1
    assert not folder.exists()
    assert sql("SELECT 1 FROM user_personal_information WHERE user_id = %s", person.id) == []
    person.call("GET", "/user/user_details", 401)


def test_uploads_must_be_real_images(person):
    for data in (b"<script>", b"\xff\xd8\xff" + b"0" * 50):
        person.call(
            "POST",
            "/user/upload-image",
            415,
            data={"field": "faceshot"},
            files={"image": ("a.jpg", data, "image/jpeg")},
        )


def test_tokens_are_not_interchangeable(person, client):
    assert client.get("/admin/users", headers=person.headers).status_code == 401
    assert client.get("/user/user_details").status_code == 401


def test_production_refuses_weak_settings():
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(env="production")
    with pytest.raises(ValueError, match="outbox"):
        Settings(env="production", jwt_secret="x" * 40)
