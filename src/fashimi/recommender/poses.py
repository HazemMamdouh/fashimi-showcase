"""Poses for a try-on. The app suggests one that suits the outfit, and the user can choose another."""

from typing import NamedTuple


class Pose(NamedTuple):
    id: str
    name: str
    instruction: str
    suits: tuple[str, ...]


POSES = (
    Pose("relaxed", "Relaxed", "standing relaxed with the weight on one leg and both arms loose at the sides",
         ("everyday", "date")),
    Pose("hand_in_pocket", "Hand in pocket", "standing at a slight angle, one hand in the pocket, shoulders relaxed",
         ("everyday", "work", "travel")),
    Pose("power", "Power stance", "standing tall and facing forward, feet shoulder-width apart, one hand on the hip",
         ("work", "formal")),
    Pose("arms_crossed", "Arms crossed", "standing straight with the arms loosely crossed, without hiding the garment",
         ("work",)),
    Pose("walking", "Walking", "caught mid-step while walking towards the camera, arms swinging naturally",
         ("travel", "everyday", "gym")),
    Pose("over_shoulder", "Over the shoulder", "turned three quarters away and looking back over one shoulder",
         ("party", "date")),
    Pose("runway", "Runway", "one foot crossed in front of the other in a runway stop, one hand on the hip",
         ("party", "formal")),
)  # fmt: skip
BY_ID = {p.id: p for p in POSES}


def suggest(occasion: str | None) -> Pose:
    word = (occasion or "").lower()
    return next((p for p in POSES if any(s in word for s in p.suits)), POSES[0])
