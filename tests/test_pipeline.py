import io
import uuid
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

from fashimi import jobs
from fashimi.ai import factory
from fashimi.ai.base import PhotoCheck, ProviderError
from fashimi.db import transaction
from fashimi.services import avatar, closet, users

from .conftest import work
from .fakes import FakeImages, FakeStylist, photo

OUTFIT = ("tee", "jeans", "sneakers")


def used(sql, person, column="try_on_used"):
    rows = sql(f"SELECT {column} AS n FROM user_limits WHERE user_id = %s", person.id)
    return rows[0]["n"] if rows else 0


def test_scan_fills_in_the_garment_and_draws_its_picture(person):
    person.with_photo()
    [item] = person.scan("jeans")["items"]
    assert (item["type"], item["size"], item["preview_status"]) == ("bottom", "S", "In Progress")
    assert work() == 1
    [saved] = person.call("POST", "/closet/fetch_closet", json={"type": ["bottom"]})
    assert saved["preview_status"] == "Completed"
    picture = Image.open(io.BytesIO(person.call("GET", f"/closet/get_item_image/{item['id']}")))
    assert picture.size == closet.CARD
    assert picture.getchannel("A").getextrema() == (0, 255)


def test_full_path_from_photo_to_worn_look(person):
    ids = person.ready(*OUTFIT)
    started = person.call("POST", "/avatar/try_on", 202, json={"item_ids": ids})
    assert started["look"]["status"] == "In Progress"
    work()
    look = person.call("GET", "/avatar/current")
    assert (look["try_on_id"], look["status"], look["kind"]) == (started["look"]["try_on_id"], "Completed", "try_on")
    assert (
        Image.open(io.BytesIO(person.call("GET", f"/avatar/get_try_on_avatar/{look['try_on_id']}"))).size
        == avatar.CANVAS
    )
    job = person.call("GET", "/avatar/jobs")[0]
    assert [s["name"] for s in job["stages"]][2] == "Render try-on"


def test_the_same_look_is_rendered_and_charged_once(person, sql):
    ids = person.ready(*OUTFIT)
    before = used(sql, person)

    def ask(order):
        return person.call("POST", "/avatar/try_on", 202, json={"item_ids": order})

    with ThreadPoolExecutor(8) as threads:  # a double tap, times four, in different orders
        answers = list(threads.map(ask, [ids, ids[::-1]] * 4))
    assert len({a["look"]["try_on_id"] for a in answers}) == 1
    assert sum(not a["cached"] for a in answers) == 1
    assert used(sql, person) == before + 1
    assert work() == 1


def test_a_new_avatar_makes_old_renders_stale(person):
    ids = person.ready(*OUTFIT)
    first = person.call("POST", "/avatar/try_on", 202, json={"item_ids": ids})
    work()
    person.call("POST", "/avatar/generate", 202)
    work()
    second = person.call("POST", "/avatar/try_on", 202, json={"item_ids": ids})
    assert not second["cached"]
    assert second["look"]["try_on_id"] != first["look"]["try_on_id"]
    work()


def test_quota_holds_under_parallel_requests(person, sql):
    person.with_photo()
    person.scan("tee")
    sql("UPDATE user_limits SET item_scan_limit = 4 WHERE user_id = %s", person.id)
    data = photo("tee")
    with ThreadPoolExecutor(8) as threads:
        codes = list(threads.map(lambda _: person.client.post("/closet/scan_item", headers=person.headers,
                     files={"file": ("tee.png", data, "image/png")}).status_code, range(10)))  # fmt: skip
    assert sorted(codes) == [202] * 3 + [429] * 7
    assert used(sql, person, "item_scan_used") == 4
    work()


def test_failed_render_retries_then_refunds(person, sql, monkeypatch):
    ids = person.ready(*OUTFIT)
    before = used(sql, person)

    class Broken:
        name = "broken"

        def render_try_on(self, brief):
            raise ProviderError("secret upstream detail")

    monkeypatch.setattr(avatar, "get_image_model", lambda task: Broken())
    look_id = person.call("POST", "/avatar/try_on", 202, json={"item_ids": ids})["look"]["try_on_id"]
    assert used(sql, person) == before + 1
    for _ in range(3):
        assert work() == 1  # one attempt, then the job waits for its backoff
        sql("UPDATE jobs SET run_at = now() WHERE status = 'queued'")
    look = person.call("GET", f"/avatar/check_try_on_status/{look_id}")
    assert look["status"] == "Failed"
    assert "secret" not in look["error"]
    assert used(sql, person) == before
    assert sql("SELECT attempts, status FROM jobs WHERE subject_id = %s AND kind = 'try_on'", look_id) == [
        {"attempts": 3, "status": "failed"}
    ]
    monkeypatch.setattr(avatar, "get_image_model", lambda task: FakeImages())
    assert person.call("POST", "/avatar/try_on", 202, json={"item_ids": ids})["job_id"]  # a failure is not cached
    work()


def test_a_crashed_worker_loses_its_job_and_cannot_write_later(person, sql):
    ids = person.ready(*OUTFIT)
    look_id = person.call("POST", "/avatar/try_on", 202, json={"item_ids": ids})["look"]["try_on_id"]
    stuck = jobs.claim("crashed")
    assert stuck and stuck.subject_id == look_id
    assert jobs.claim("second") is None  # still leased
    sql("UPDATE jobs SET locked_until = now() - interval '1 s' WHERE id = %s", stuck.id)
    taken = jobs.claim("second")
    assert (taken.id, taken.attempts) == (stuck.id, 2)
    jobs.process(stuck, "crashed")  # comes back from the dead
    assert person.call("GET", f"/avatar/check_try_on_status/{look_id}")["status"] == "In Progress"
    jobs.process(taken, "second")
    assert person.call("GET", f"/avatar/check_try_on_status/{look_id}")["status"] == "Completed"


def test_workers_never_share_a_job(person):
    person.with_photo()
    for _ in range(6):
        person.scan("tee")
    with ThreadPoolExecutor(6) as threads:
        claimed = [j for j in threads.map(lambda n: jobs.claim(f"w{n}"), range(6)) if j]
    assert len({j.id for j in claimed}) == 6
    owners = {j.id: f"w{n}" for n, j in enumerate(claimed)}  # map() keeps the order of its input
    for job in claimed:
        jobs.process(job, owners[job.id])
    assert all(i["preview_status"] == "Completed" for i in person.call("POST", "/closet/fetch_closet"))


def test_outfit_rules(person, other):
    top, jeans, dress = person.ready("tee", "jeans", "dress")
    person.call("POST", "/avatar/try_on", 422, json={"item_ids": [top]})
    person.call("POST", "/avatar/try_on", 202, json={"item_ids": [dress]})
    other.ready()
    other.call("POST", "/avatar/try_on", 404, json={"item_ids": [top, jeans]})  # not their clothes
    work()


def test_other_people_cannot_see_or_change_your_things(person, other):
    [item] = person.ready("tee")
    look = person.call("GET", "/avatar/current")["try_on_id"]
    for method, path in [
        ("GET", f"/closet/get_item_image/{item}"),
        ("POST", f"/closet/{item}/archive"),
        ("GET", f"/avatar/get_try_on_avatar/{look}"),
        ("GET", f"/avatar/check_try_on_status/{look}"),
        ("POST", f"/avatar/try_ons/{look}/toggle_favorite"),
    ]:
        other.call(method, path, 404)
    other.call("PATCH", f"/closet/modify_item/{item}", 404, json={"name": "mine"})
    assert other.call("POST", "/avatar/try_ons/search", json={}) == []


def test_archive_and_restore_keep_the_row_intact(person):
    [item] = person.ready("tee")
    [before] = person.call("POST", "/closet/fetch_closet")
    person.call("POST", f"/closet/{item}/archive")
    assert person.call("POST", "/closet/fetch_closet") == []
    assert person.call("POST", "/closet/fetch_archive_closet") == [before]
    person.call("POST", f"/closet/{item}/restore")
    assert person.call("POST", "/closet/fetch_closet") == [before]


def test_exactly_one_look_is_worn(person, sql):
    ids = person.ready(*OUTFIT)
    avatar_id = person.call("GET", "/avatar/current")["try_on_id"]
    look_id = person.call("POST", "/avatar/try_on", 202, json={"item_ids": ids})["look"]["try_on_id"]
    person.call("POST", f"/avatar/try_ons/{look_id}/activate", 409)  # not finished
    assert person.call("GET", "/avatar/current")["try_on_id"] == avatar_id  # and the old one stays on
    work()
    with ThreadPoolExecutor(6) as threads:
        list(threads.map(lambda i: person.call("POST", f"/avatar/try_ons/{i}/activate"), [avatar_id, look_id] * 6))
    assert sql("SELECT count(*) AS n FROM user_try_ons WHERE user_id = %s AND is_active", person.id) == [{"n": 1}]
    worn = person.call("GET", "/avatar/current")["try_on_id"]
    person.call("POST", f"/avatar/try_ons/{worn}/archive", 409)


def test_one_photo_becomes_several_garments_for_one_scan(person, sql):
    person.with_photo()
    result = person.scan("shirt", "chinos", "blazer")
    assert [i["type"] for i in result["items"]] == ["top", "bottom", "outerwear"]
    assert len({i["scan_id"] for i in result["items"]}) == 1
    assert len(result["job_ids"]) == 3 == work()
    assert used(sql, person, "item_scan_used") == 1
    # Every picture is drawn from the whole original photo and the description of one garment.
    assert sorted(FakeImages.calls) == [
        ("garment", (240, 240), n) for n in ("Blue shirt", "Navy blazer", "Olive chinos")
    ]


def test_an_empty_photo_costs_nothing(person, sql):
    person.with_photo()
    assert "garment" in person.scan(expect=422)["detail"]
    assert used(sql, person, "item_scan_used") == 0


def test_a_scan_is_refunded_only_when_every_garment_failed(person, sql):
    person.with_photo()
    person.scan("shirt", "chinos", "blazer")
    for n in range(3):
        job = jobs.claim(f"w{n}")
        with transaction() as conn:
            closet._preview_failed(conn, job, "x")
        assert used(sql, person, "item_scan_used") == (0 if n == 2 else 1)
    sql("UPDATE jobs SET status = 'failed' WHERE user_id = %s", person.id)


def test_a_photo_without_a_face_is_not_a_selfie(person):
    assert "face" in person.add_face("sneakers", expect=422)["detail"]


def test_without_a_key_nothing_is_charged_and_the_message_helps(person, sql, monkeypatch):
    person.with_photo()
    monkeypatch.setattr(closet, "get_stylist", factory.get_stylist)
    assert "FASHIMI_OPENAI_API_KEY" in person.scan("tee", expect=503)["detail"]
    monkeypatch.setattr(avatar, "get_image_model", factory.get_image_model)
    person.call("POST", "/avatar/generate", 503)
    assert (used(sql, person, "item_scan_used"), used(sql, person)) == (0, 0)


def test_the_avatar_is_built_from_the_selfie_and_the_sizes(person):
    person.ready()
    [(kind, _, body)] = FakeImages.calls
    assert kind == "avatar"
    assert body.sources == {"chest": "size", "waist": "size", "hip": "size"}


def test_the_pose_is_part_of_the_look(person):
    ids = person.ready(*OUTFIT)
    looks = [
        person.call("POST", "/avatar/try_on", 202, json={"item_ids": ids, "pose": p})
        for p in ("suggested", "walking", "walking")
    ]
    assert [x["cached"] for x in looks] == [False, False, True]
    work()
    look = person.call("GET", f"/avatar/check_try_on_status/{looks[1]['look']['try_on_id']}")
    assert "walking" in look["pose_text"]
    person.call("POST", "/avatar/try_on", 422, json={"item_ids": ids, "pose": "flying"})


def test_generated_outfit_explains_itself(person):
    ids = person.ready(*OUTFIT)
    result = person.call("POST", "/avatar/ai_generate_outfit", 202, json={"occasion": "Everyday"})
    assert set(result["look"]["items_used"]) == set(ids)
    assert set(result["breakdown"]) == {"relevance", "taste", "formality", "weather", "colour", "novelty"}
    assert "navy jeans" in result["rationale"]
    work()


def test_similar_garments_come_first(person):
    jeans, *others = person.ready("jeans", "blazer", "sneakers")
    similar = [i["id"] for i in person.call("GET", f"/closet/{jeans}/similar")]
    assert sorted(similar) == sorted(others)
    assert similar[0] == others[0]  # both are navy


def test_a_scan_of_someone_else_stays_theirs(person, other):
    [item] = person.ready("tee")
    assert other.call("GET", f"/closet/{item}/similar") == []
    assert uuid.UUID(person.call("POST", "/closet/fetch_closet")[0]["scan_id"])


def test_a_selfie_needs_a_working_check_and_an_adult(person, monkeypatch):
    class Doubt(FakeStylist):
        def check_photo(self, photo):
            return PhotoCheck(face_visible=True, appears_adult=False)

    class Down(FakeStylist):
        def check_photo(self, photo):
            raise ProviderError("timeout")

    monkeypatch.setattr(users, "get_stylist", Doubt)
    assert "adults" in person.add_face(expect=422)["detail"]
    monkeypatch.setattr(users, "get_stylist", Down)
    person.add_face(expect=502)
    monkeypatch.setattr(users, "get_stylist", factory.get_stylist)
    person.add_face(expect=503)
