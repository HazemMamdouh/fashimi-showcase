"""Tests run against a real PostgreSQL: the interesting behaviour lives in its constraints and locks.

Set FASHIMI_TEST_DATABASE_URL to a server where a scratch database can be created and dropped.
"""

import os
import uuid

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

SERVER = os.environ.get("FASHIMI_TEST_DATABASE_URL", "postgresql://fashimi:fashimi@localhost:5432/fashimi")
NAME = f"fashimi_test_{uuid.uuid4().hex[:8]}"
for key in [k for k in os.environ if k.startswith("FASHIMI_")]:
    del os.environ[key]
os.environ |= {
    "FASHIMI_DATABASE_URL": make_conninfo(**{**conninfo_to_dict(SERVER), "dbname": NAME}),
    "FASHIMI_RUN_WORKER": "false",
}

from fastapi.testclient import TestClient  # noqa: E402

from fashimi import db, jobs, storage  # noqa: E402
from fashimi.config import get_settings  # noqa: E402
from fashimi.main import create_app  # noqa: E402
from fashimi.services import avatar, closet, persona, users  # noqa: E402

from .fakes import FakeImages, FakeStylist, photo  # noqa: E402


@pytest.fixture(scope="session")
def client(tmp_path_factory):
    get_settings().storage_dir = tmp_path_factory.mktemp("storage")
    with psycopg.connect(SERVER, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{NAME}"')
    try:
        assert db.migrate()
        assert db.migrate() == []  # a second run finds nothing to do
        with TestClient(create_app()) as c:
            yield c
    finally:
        db.close_pool()
        storage.get_storage.cache_clear()
        with psycopg.connect(SERVER, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE "{NAME}" WITH (FORCE)')


@pytest.fixture(autouse=True)
def models(monkeypatch):
    """The hosted models are replaced everywhere. FashionCLIP and the recommender are the real ones."""
    FakeImages.calls.clear()
    for module in (avatar, closet, persona, users):
        monkeypatch.setattr(module, "get_stylist", FakeStylist)
    for module in (avatar, closet):
        monkeypatch.setattr(module, "get_image_model", lambda task: FakeImages())


class Person:
    """A signed-in user. Calls return JSON and check the status code."""

    password = "blue-ladder-42"

    def __init__(self, client):
        self.client = client
        self.email = f"{uuid.uuid4().hex[:10]}@example.com"
        self.id = client.post("/create-user", json={"email": self.email, "password": self.password}).json()["user_id"]
        assert client.get(self.last_link()).status_code == 200
        self.sign_in()

    def last_link(self):
        mail = self.client.get("/dev/mailbox", params={"email": self.email}).json()[0]
        return mail["link"].removeprefix("http://localhost:8000")

    def sign_in(self, password=None):
        r = self.client.post("/token", data={"username": self.email, "password": password or self.password})
        assert r.status_code == 200, r.text
        self.headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def call(self, method, path, expect=None, **kwargs):
        r = self.client.request(method, path, headers=self.headers, **kwargs)
        assert r.status_code == expect if expect else r.status_code < 300, f"{r.status_code} {r.text}"
        return r.json() if "json" in r.headers.get("content-type", "") else r.content

    def scan(self, *names, expect=None):
        files = {"file": ("photo.png", photo(*names), "image/png")}
        return self.call("POST", "/closet/scan_item", expect, files=files)

    def add_face(self, name="face", expect=None):
        files = {"image": ("f.png", photo(name), "image/png")}
        return self.call("POST", "/user/upload-image", expect, data={"field": "faceshot"}, files=files)

    def with_photo(self):
        self.call("POST", "/user/personal-info", json={"full_name": "T", "birthdate": "1990-01-01", "gender": "female",
                  "height_cm": 170, "top_size": "M", "bottom_size": "S", "footwear_size": "6", "size_system": "UK", "fits": ["Tops:Slim Fit"],
                  "style_preferences": ["classic"]})  # fmt: skip
        self.add_face()
        return self

    def ready(self, *garments):
        """Profile, avatar and scanned garments, with every job finished. Returns the garment ids."""
        self.with_photo().call("POST", "/avatar/generate", 202)
        ids = [i["id"] for i in self.scan(*garments)["items"]] if garments else []
        work()
        return ids


def work():
    """Runs every queued job in this thread."""
    done = 0
    while job := jobs.claim("test"):
        jobs.process(job, "test")
        done += 1
    return done


@pytest.fixture
def person(client):
    return Person(client)


@pytest.fixture
def other(client):
    return Person(client)


@pytest.fixture
def sql(client):
    def run(query, *params):
        with db.transaction() as conn:
            cursor = conn.execute(query, params)
            return cursor.fetchall() if cursor.description else None

    return run
