"""What the server can draw. A caller sends one of three tasks, never a free prompt.

A self-hosted model has no provider that refuses misuse. So the server itself keeps to a plain studio, a fixed list
of poses and dressed people. The pose ids are the same as in `fashimi/recommender/poses.py`.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, Field

Wearable = Literal[
    "top", "bottom", "one_piece", "outerwear", "loungewear", "footwear", "headwear", "accessory", "activewear",
    "sportswear", "uniform", "costume",
]  # fmt: skip
WORDS = {
    "top": "top", "bottom": "bottoms", "one_piece": "dress or jumpsuit", "outerwear": "jacket, worn open over the top",
    "loungewear": "loungewear", "footwear": "shoes", "headwear": "headwear", "accessory": "accessory",
    "activewear": "activewear", "sportswear": "sportswear", "uniform": "uniform", "costume": "costume",
}  # fmt: skip
POSES = {
    "neutral": "standing relaxed and facing the camera, arms slightly away from the body",
    "relaxed": "standing relaxed with the weight on one leg and both arms loose at the sides",
    "hand_in_pocket": "standing at a slight angle, one hand in the pocket, shoulders relaxed",
    "power": "standing tall and facing forward, feet shoulder-width apart, one hand on the hip",
    "arms_crossed": "standing straight with the arms loosely crossed",
    "walking": "walking towards the camera, caught mid-step, arms swinging naturally",
    "over_shoulder": "turned three quarters away and looking back over one shoulder",
    "runway": "in a runway stop, one foot crossed in front of the other, one hand on the hip",
}
STUDIO = (
    "Full-length studio photo, the whole body from head to shoes in the frame, plain pure white background, "
    "soft even light, photorealistic."
)


class GarmentTask(BaseModel):
    task: Literal["garment"]
    name: str = Field(max_length=80)
    description: str = Field(max_length=900)
    footwear: bool = False


class AvatarTask(BaseModel):
    task: Literal["avatar"]
    gender: Literal["female", "male", "other"]
    height_cm: float = Field(ge=120, le=230)
    weight_kg: float = Field(ge=30, le=300)


class TryOnTask(BaseModel):
    task: Literal["try_on"]
    pose: str
    garments: list[Wearable] = Field(min_length=1, max_length=8)


Task = Annotated[GarmentTask | AvatarTask | TryOnTask, Field(discriminator="task")]


def garment(t: GarmentTask) -> str:
    what = "one matching pair, side by side" if t.footwear else "laid flat, front view"
    return (
        f"Product photo of only the {t.name} from image 1. {t.description} "
        f"The {t.name} is {what}, complete and centred with a small margin, with exactly the same colours, pattern, "
        "fabric, buttons and logo as in image 1. Nobody is wearing it. Plain pure white background, soft even light."
    )


def build(height_cm: float, weight_kg: float) -> str:
    """Image models do not read centimetres, so the numbers become words."""
    index = weight_kg / (height_cm / 100) ** 2
    steps = (
        (18.5, "a very slim, narrow build"),
        (21.5, "a slim build"),
        (25, "an average build"),
        (27, "a sturdy build with a broad chest and waist"),
        (31, "a heavy-set, stocky build with a wide waist and full arms and legs"),
    )
    shape = next((words for limit, words in steps if index < limit), "a large, plus-size build with a very wide waist")
    stature = "short" if height_cm < 160 else "tall" if height_cm > 180 else "medium height"
    return f"{stature}, with {shape}"


def avatar(t: AvatarTask) -> str:
    person = {"female": "woman", "male": "man", "other": "person"}[t.gender]
    return (
        f"The {person} from image 1, {POSES['neutral']}. The body is {build(t.height_cm, t.weight_kg)}. Keep the face, skin tone, "
        "hair, glasses and any head covering exactly as in image 1. Dressed in a plain light-grey long-sleeved T-shirt, "
        f"dark straight trousers and white trainers. {STUDIO}"
    )


def try_on(t: TryOnTask, sheet_from: int | None) -> str:
    """`sheet_from` is the index of the first garment that shares the last picture with others."""
    lines, last = [], t.garments[sheet_from:] if sheet_from is not None else []
    for n, kind in enumerate(t.garments[:sheet_from], start=2):
        lines.append(f"the {WORDS[kind]} from image {n}")
    if last:
        lines.append(f"the {', the '.join(WORDS[k] for k in last)} shown together in image {2 + len(lines)}")
    return (
        f"The person from image 1, {POSES[t.pose]}, now fully dressed in {', and '.join(lines)}. "
        "These replace the clothes in image 1. Every garment keeps its exact colour, pattern, cut and logo. "
        "Keep the face, skin tone, hair, body shape, glasses and any head covering exactly as in image 1. "
        f"{STUDIO}"
    )
