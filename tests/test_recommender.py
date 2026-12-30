"""The policy, with made-up garments. No embeddings, so FashionCLIP's two signals stay neutral where possible."""

import pytest

from fashimi.ai.base import OutfitRequest
from fashimi.recommender import policy, poses

AXES = [[float(i == k) for i in range(512)] for k in (0, 1)]
HEX = {"white": "#eeeeee", "red": "#d02020", "green": "#20b040", "navy": "#202a50"}


def garment(id, type, colour="white", formality=0.4, weather="mild", **words):
    return {"id": id, "name": f"Item {id}", "type": type, "color_hex": HEX[colour], "weather": weather,
            "formality": formality, "embedding": None, **words}  # fmt: skip


def best(closet, taste=None, **request):
    found = policy.recommend(OutfitRequest(**request), closet, taste)
    return found[0] if found else None


BASIC = [garment(1, "top"), garment(2, "bottom"), garment(3, "outerwear", weather="cold"), garment(4, "footwear")]


def test_coats_follow_the_temperature():
    assert 3 in best(BASIC, temperature_c=4).item_ids
    assert 3 not in best(BASIC, temperature_c=31).item_ids


def test_dresses_for_the_occasion():
    closet = [garment(1, "top", formality=0.65), garment(2, "top", formality=0.05), garment(3, "bottom", formality=0.6)]
    assert best(closet, occasion="Work / Office").item_ids == [1, 3]
    closet[2]["formality"] = 0.1
    assert best(closet, occasion="Gym / Active").item_ids == [2, 3]


def test_a_formal_event_gets_the_dress_jacket_and_dressy_accessories():
    closet = [
        garment(1, "top", formality=0.9), garment(2, "bottom", formality=0.9), garment(3, "outerwear", formality=0.95),
        garment(4, "accessory", formality=0.95, embedding=AXES[0]), garment(5, "accessory", formality=0.1, embedding=AXES[1]),
    ]  # fmt: skip
    assert best(closet, occasion="Formal Event", temperature_c=20).item_ids == [1, 2, 3, 4]
    assert 3 not in best(closet, occasion="Formal Event", temperature_c=33).item_ids


def test_brands_keep_their_capitals():
    closet = [
        garment(1, "top") | {"name": "Black T-Shirt"},
        garment(2, "bottom") | {"name": "Levis Jeans", "brand": "Levis"},
    ]
    assert "the black t-shirt and Levis Jeans" in best(closet).rationale


def test_colours_that_clash_lose():
    closet = [garment(1, "top", "red"), garment(2, "bottom", "green"), garment(3, "bottom", "navy")]
    assert best(closet).item_ids == [1, 3]


def test_does_not_repeat_the_last_look():
    closet = [garment(1, "top"), garment(2, "top"), garment(3, "bottom")]
    assert best(closet, policy.Taste(recent=[[1, 3]])).item_ids == [2, 3]


def test_suggestions_differ_in_the_main_garment():
    closet = [*(garment(n, "top") for n in range(1, 5)), garment(9, "bottom")]
    tops = [s.item_ids[0] for s in policy.recommend(OutfitRequest(), closet)]
    assert len(tops) == len(set(tops)) == 3


def test_an_incomplete_closet_gets_no_outfit():
    assert best(BASIC[:1]) is None
    assert best([]) is None


def test_scores_stay_between_zero_and_one():
    for temperature in (None, -20, 45):
        for s in policy.recommend(OutfitRequest(temperature_c=temperature), BASIC):
            assert 0 <= s.score <= 1
            assert all(0 <= v <= 1 for v in s.breakdown.values())


def test_layers_go_on_in_order():
    order = [i["type"] for i in policy.layer_order([BASIC[2], BASIC[0], BASIC[3], BASIC[1]])]
    assert order == ["footwear", "bottom", "top", "outerwear"]


@pytest.mark.parametrize(
    ("occasion", "pose"), [("work", "hand_in_pocket"), ("party", "over_shoulder"), (None, "relaxed")]
)
def test_pose_suits_the_occasion(occasion, pose):
    assert poses.suggest(occasion).id == pose
