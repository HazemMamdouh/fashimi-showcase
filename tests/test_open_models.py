"""The open models: the real client against the real image server, with only the GPU replaced."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from fashimi.ai import factory
from fashimi.ai.base import (
    AvatarBrief,
    Body,
    GarmentAnalysis,
    GarmentCaption,
    LookDirection,
    NotConfigured,
    ProviderError,
    Refused,
    TryOnBrief,
)
from fashimi.ai.open_models import OpenImages, OpenStylist, grammar
from fashimi.config import Settings
from fashimi.recommender import poses

sys.path.insert(0, str(Path(__file__).parent.parent / "gpu"))
import prompts as gpu_prompts  # noqa: E402
import safety  # noqa: E402
import server  # noqa: E402

SETTINGS = Settings(open_text_url="http://qwen/v1", open_image_url="http://flux")
PICTURE = Image.new("RGBA", (64, 96), (200, 40, 40, 255))
BODY = Body("male", 182, 92, 110, 96, 104, 84)
SHIRT = GarmentAnalysis(
    name="Checked shirt", type="top", color="red", color_hex="#c03030", event="e", style="s", occasion="o",
    weather="mild", description="Red and navy check, two chest pockets.", render_prompt="r",
)  # fmt: skip


class FakeFlux:
    mode = "test"

    def __init__(self):
        self.calls = []

    def draw(self, prompt, references, portrait, seed):
        self.calls.append((prompt, references, portrait))
        return Image.new("RGB", (64, 96) if portrait else (64, 64), "white")


class FakeChecker:
    refuse = False

    def check(self, image):
        if self.refuse:
            raise safety.Refused("no")


@pytest.fixture
def gpu():
    flux, checker = FakeFlux(), FakeChecker()
    with TestClient(server.create_app(flux, checker)) as client:
        yield SimpleNamespace(flux=flux, checker=checker, client=client, images=OpenImages(SETTINGS, client))


def look(*kinds, pose="", occasion="party"):
    items = [({"id": n, "name": f"Item {n}", "type": k}, PICTURE) for n, k in enumerate(kinds)]
    captions = [GarmentCaption(item_id=n, caption="x") for n in range(len(kinds))]
    return TryOnBrief(
        PICTURE, items, LookDirection(name="n", pose=pose, style="s", occasion=occasion, garments=captions)
    )


def test_a_garment_comes_from_the_photo_and_its_description(gpu):
    assert gpu.images.render_garment(PICTURE, SHIRT).size == (64, 64)
    prompt, references, _ = gpu.flux.calls[0]
    assert "Checked shirt from image 1. Red and navy check" in prompt
    assert len(references) == 1


def test_the_avatar_prompt_puts_the_numbers_into_words(gpu):
    assert gpu.images.render_avatar(AvatarBrief(PICTURE, BODY)).size == (64, 96)
    assert "The body is tall, with a heavy-set, stocky build" in gpu.flux.calls[0][0]


def test_a_try_on_uses_one_of_the_fixed_poses(gpu):
    gpu.images.render_try_on(look("bottom", "top", pose=poses.BY_ID["walking"].instruction))
    gpu.images.render_try_on(look("bottom", "top", pose="anything the language model wrote"))
    assert "walking towards the camera" in gpu.flux.calls[0][0]
    assert "anything" not in gpu.flux.calls[1][0]
    assert "looking back over one shoulder" in gpu.flux.calls[1][0]  # suggested for a party
    assert "bottoms from image 2, and the top from image 3" in gpu.flux.calls[0][0]


def test_many_garments_share_the_last_picture(gpu):
    gpu.images.render_try_on(look("footwear", "bottom", "top", "outerwear", "headwear"))
    prompt, references, _ = gpu.flux.calls[0]
    assert len(references) == server.MAX_REFERENCES
    assert "the top from image 2" in prompt
    assert "the bottoms, the shoes, the headwear shown together in image 4" in prompt


def test_the_server_refuses_what_it_should_not_draw(gpu):
    with pytest.raises(ProviderError, match="422"):
        gpu.images.render_try_on(look("innerwear", "bottom"))
    free = {"task": "try_on", "pose": "lying on a beach", "garments": ["top"]}
    files = [("images", ("a.png", b"", "image/png"))]
    assert gpu.client.post("/render", data={"task": json.dumps(free)}, files=files).status_code == 422
    assert not gpu.flux.calls
    gpu.checker.refuse = True
    with pytest.raises(Refused):
        gpu.images.render_avatar(AvatarBrief(PICTURE, BODY))
    assert not gpu.flux.calls  # the photo was checked before anything was drawn


def test_both_sides_know_the_same_poses():
    assert {p.id for p in poses.POSES} == set(gpu_prompts.POSES) - {"neutral"}


def test_a_tall_figure_is_checked_in_parts():
    figure = Image.new("RGB", (300, 600), "white")
    figure.paste((90, 60, 50), (100, 50, 200, 550))
    assert [p.size for p in safety.parts(figure)] == [(100, 500), (100, 300), (100, 300)]


def qwen(answer, seen):
    from openai import OpenAI

    def reply(request):
        seen.update(json.loads(request.content))
        message = {"role": "assistant", "content": json.dumps(answer)}
        return httpx.Response(200, json={"choices": [{"index": 0, "message": message}]})

    http = httpx.Client(transport=httpx.MockTransport(reply))
    return OpenStylist(SETTINGS, OpenAI(base_url="http://qwen/v1", api_key="x", http_client=http))


def test_qwen_answers_in_the_schema_it_was_given():
    seen = {}
    garment = {
        "name": "Checked shirt", "type": "top", "color": "red", "color_hex": "C03030", "description": "Cotton shirt.",
        "pattern_and_details": "Red and navy check.", "event": "e", "style": "s", "occasion": "o", "weather": "mild",
        "brand": "unknown",
    }  # fmt: skip
    stylist = qwen({"garments": [garment, {**garment, "color_hex": "red"}]}, seen)
    first, second = stylist.find_garments(PICTURE.convert("RGB"))
    assert (first.color_hex, second.color_hex) == ("#c03030", "#808080")
    assert first.description == "Cotton shirt. Red and navy check."
    assert seen["model"] == "qwen3-vl:8b-instruct"
    assert seen["messages"][1]["content"][0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "SeenGarment" in seen["response_format"]["json_schema"]["schema"]["$defs"]


def test_an_empty_list_is_asked_again_as_one_item():
    boot = {
        "name": "brown boots", "type": "footwear", "color": "brown", "color_hex": "#604020", "description": "Boots.",
        "pattern_and_details": "", "event": "e", "style": "s", "occasion": "o", "weather": "cold", "brand": "unknown",
    }  # fmt: skip
    answers = [
        {"garments": []},
        {"is_wearable": True, "item": boot},
        {"garments": []},
        {"is_wearable": False, "item": boot},
    ]

    def reply(request):
        message = {"role": "assistant", "content": json.dumps(answers.pop(0))}
        return httpx.Response(200, json={"choices": [{"index": 0, "message": message}]})

    from openai import OpenAI

    http = httpx.Client(transport=httpx.MockTransport(reply))
    stylist = OpenStylist(SETTINGS, OpenAI(base_url="http://qwen/v1", api_key="x", http_client=http))
    assert [g.name for g in stylist.find_garments(PICTURE)] == ["Brown boots"]
    assert stylist.find_garments(PICTURE) == []


def test_a_small_model_does_not_turn_an_upright_selfie():
    check = qwen({"rotate_clockwise": 90, "face_visible": True, "appears_adult": True}, {}).check_photo(PICTURE)
    assert (check.rotate_clockwise, check.face_visible) == (0, True)


def test_grammar_keeps_fields_that_share_a_name_with_a_keyword():
    slim = grammar({"type": "object", "properties": {"title": {"type": "string", "maxLength": 5, "title": "T"}}})
    assert slim["properties"] == {"title": {"type": "string", "maxLength": 5}}
    assert grammar({"type": "string", "maxLength": 5000})["maxLength"] == 900


def test_your_own_gpu_comes_first():
    own = Settings(open_text_url="http://q", open_image_url="http://f", openai_api_key="a", gemini_api_key="b")
    assert {factory._choose(own, job) for job in factory.PREFERRED} == {"open"}
    mixed = Settings(open_text_url="http://q", openai_api_key="a", try_on_provider="openai")
    assert [factory._choose(mixed, j) for j in ("stylist", "garment", "try_on")] == ["open", "openai", "openai"]
    with pytest.raises(NotConfigured, match="FASHIMI_OPEN_IMAGE_URL"):
        factory._choose(Settings(avatar_provider="open"), "avatar")
