"""The recommendation policy: rules first, then a score.

In production the recommender is a model fine-tuned in-house. It is not published. Here an open-source
fashion model (Marqo FashionCLIP) supplies the taste and this policy supplies the judgement.

1. Build every complete outfit from the garments in the closet.
2. Drop the ones that break a hard rule.
3. Score the rest on six signals and return a varied shortlist, best first, with the reasons.
"""

import itertools
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from ..ai.base import OutfitRequest
from . import clip
from .vocabulary import hsv

Item = dict[str, Any]
Outfit = tuple[Item, ...]

UPPER = {"top", "activewear", "sportswear", "loungewear"}
LAYERS = {"footwear": 0, "bottom": 1, "one_piece": 1, "outerwear": 3}
WARMTH = {"hot": 0, "warm": 1, "mild": 2, "rainy": 3, "cold": 4}


@dataclass(frozen=True)
class Occasion:
    phrase: str
    formality: float


OCCASIONS = {
    "Everyday": Occasion("every day", 0.35),
    "Work / Office": Occasion("the office", 0.68),
    "Party / Night Out": Occasion("a night out", 0.55),
    "Date": Occasion("a date", 0.55),
    "Travel / Airport": Occasion("a travel day", 0.25),
    "Gym / Active": Occasion("the gym", 0.06),
    "Formal Event": Occasion("a formal event", 0.9),
}
BRIGHT_MOODS, QUIET_MOODS = {"Bold", "Happy", "Adventurous"}, {"Lazy / Low Effort", "Moody / Dark", "Chill"}


@dataclass(frozen=True)
class Weights:
    """How much each signal counts. Every signal lies between 0 and 1."""

    relevance: float = 2.0  # FashionCLIP: does it look like the request?
    taste: float = 1.2  # FashionCLIP: does it look like the user's styles and favourites?
    formality: float = 2.5  # right for the occasion, and consistent within the outfit
    weather: float = 2.5
    colour: float = 1.5
    novelty: float = 1.0  # not what they wore recently


@dataclass(frozen=True)
class Taste:
    styles: list[str] = field(default_factory=list)
    recent: list[list[int]] = field(default_factory=list)  # garment ids of the latest looks


@dataclass(frozen=True)
class Suggestion:
    items: Outfit
    score: float
    breakdown: dict[str, float]
    rationale: str

    @property
    def item_ids(self) -> list[int]:
        return [i["id"] for i in self.items]


# --- Rules -----------------------------------------------------------------------------------------


def layer_order(items: list[Item]) -> list[Item]:
    """Innermost garment first: shoes and trousers, then tops, then coats, then everything else."""
    return sorted(items, key=lambda i: (LAYERS.get(i["type"], 2 if i["type"] in UPPER else 4), i["id"]))


def is_complete(items: list[Item] | Outfit) -> bool:
    types = [i["type"] for i in items]
    return "one_piece" in types or ("bottom" in types and any(t in UPPER for t in types))


def _formality(item: Item) -> float:
    value = item.get("formality")
    return 0.4 if value is None else float(value)


def _has(outfit: Outfit, kind: str) -> bool:
    return any(i["type"] == kind for i in outfit)


Rule = Callable[[Outfit, OutfitRequest, set[str]], bool]
DRESSY = 0.7


def _dress_jacket(outfit: Outfit | list[Item]) -> bool:
    return any(i["type"] == "outerwear" and _formality(i) >= DRESSY for i in outfit)


RULES: dict[str, Rule] = {
    "no coat in the heat": lambda o, r, _: r.temperature_c is None or r.temperature_c < 25 or not _has(o, "outerwear"),
    "a coat in the cold, if there is one": lambda o, r, owned: (
        r.temperature_c is None or r.temperature_c >= 12 or _has(o, "outerwear") or "outerwear" not in owned
    ),
    "nothing sporty at formal events": lambda o, r, _: r.occasion != "Formal Event" or min(map(_formality, o)) >= 0.28,
    "nothing formal at the gym": lambda o, r, _: r.occasion != "Gym / Active" or max(map(_formality, o)) <= 0.5,
    "shoes, if there are any": lambda o, _, owned: _has(o, "footwear") or "footwear" not in owned,
    # A tuxedo without its jacket is half an outfit.
    "a dress jacket when formal": lambda o, r, owned: (
        r.occasion != "Formal Event"
        or "dress jacket" not in owned
        or _has(o, "one_piece")
        or (r.temperature_c or 0) > 28
        or _dress_jacket(o)
    ),
}


# --- Signals ---------------------------------------------------------------------------------------


def _affinity(closet: list[Item], target: clip.Vector | None) -> dict[int, float]:
    """How close each garment is to a target vector, ranked against others of its own type.

    Raw CLIP similarities all sit in a narrow band, and shoes sit lower than dresses. Comparing within a
    type and squashing the difference makes them usable.
    """
    if target is None:
        return {}
    known = [i for i in closet if i.get("embedding") is not None]
    if not known:
        return {}
    raw = {i["id"]: float(np.asarray(i["embedding"], np.float32) @ target) for i in known}
    spread = float(np.std(list(raw.values()))) or 1.0
    result = {}
    for item in known:
        peers = [raw[i["id"]] for i in known if i["type"] == item["type"]]
        result[item["id"]] = float(1 / (1 + np.exp(-1.5 * (raw[item["id"]] - np.mean(peers)) / spread)))
    return result


def _request_vector(request: OutfitRequest) -> clip.Vector:
    style = request.style_intention.split(" / ")[0].lower()
    texts = (
        f"{style} clothes for {OCCASIONS[request.occasion].phrase}",
        f"a {request.mood.split(' / ')[0].lower()} {style} outfit",
    )
    mean = clip.embed_texts(texts).mean(axis=0)
    return mean / np.linalg.norm(mean)


def _taste_vector(closet: list[Item], taste: Taste) -> clip.Vector | None:
    parts = [np.asarray(i["embedding"], np.float32) for i in closet if i.get("is_favorite") and i.get("embedding")]
    if taste.styles:
        parts += list(clip.embed_texts(tuple(f"{s.lower()} style clothing" for s in taste.styles)))
    if not parts:
        return None
    mean = np.mean(parts, axis=0)
    return mean / np.linalg.norm(mean)


def _is_neutral(value: tuple[float, float, float]) -> bool:
    hue, saturation, brightness = value
    return saturation < 0.22 or brightness < 0.2 or (0.55 < hue < 0.72 and brightness < 0.45)


def harmony(outfit: Outfit) -> tuple[float, str]:
    """Neutrals go with everything. Two colours should be neighbours or opposites on the wheel."""
    colours = [hsv(i.get("color_hex") or "#808080") for i in outfit]
    hues = [c[0] for c in colours if not _is_neutral(c)]
    if len(hues) <= 1:
        return 1.0, "one colour against neutrals" if hues else "an all-neutral palette"
    worst = 1.0
    for a, b in itertools.combinations(hues, 2):
        distance = min(abs(a - b), 1 - abs(a - b))  # 0 is the same hue, 0.5 is opposite
        worst = min(worst, 1.0 if distance < 0.09 else 0.85 if distance > 0.38 else 0.35)
    return worst, "colours that sit well together" if worst > 0.8 else "a deliberate colour contrast"


def _weather(outfit: Outfit, temperature: int | None) -> float:
    if temperature is None:
        return 0.5
    target = next((w for limit, w in ((8, 5), (13, 4), (18, 3), (23, 2), (28, 1)) if temperature < limit), 0)
    clothes = [WARMTH[i.get("weather") or "mild"] for i in outfit if i["type"] not in ("footwear", "outerwear")]
    coats = [
        0.5
        if _formality(i) >= DRESSY and i.get("weather") != "rainy"
        else max(0.5, WARMTH[i.get("weather") or "mild"] - 1)
        for i in outfit
        if i["type"] == "outerwear"
    ]
    return max(0.0, 1 - abs(sum(clothes) / len(clothes) + sum(coats) - target) / 4)


def _score(
    outfit: Outfit, request: OutfitRequest, relevance: dict[int, float], liking: dict[int, float], taste: Taste
) -> dict[str, float]:
    def mean(values: dict[int, float]) -> float:
        return sum(values.get(i["id"], 0.5) for i in outfit) / len(outfit)

    levels = [_formality(i) for i in outfit]
    target = OCCASIONS[request.occasion].formality
    # The dressiest garment sets the tone: a blazer lifts a shirt and chinos.
    off_target = abs((sum(levels) / len(levels) + max(levels)) / 2 - target)
    if request.occasion == "Formal Event":  # here every garment counts, and nothing is too dressy
        off_target = max(0.0, target - sum(levels) / len(levels))
    ids = {i["id"] for i in outfit}
    overlap = max((len(ids & set(r)) / len(ids | set(r)) for r in taste.recent if r), default=0.0)
    colour, _ = harmony(outfit)
    vivid = max(s * v for _, s, v in (hsv(i.get("color_hex") or "#808080") for i in outfit))
    mood = vivid if request.mood in BRIGHT_MOODS else 1 - vivid if request.mood in QUIET_MOODS else 0.5
    return {
        "relevance": mean(relevance),
        "taste": mean(liking),
        "formality": max(0.0, 1 - 1.6 * off_target - 0.35 * (max(levels) - min(levels))),
        "weather": _weather(outfit, request.temperature_c),
        "colour": 0.7 * colour + 0.3 * mood,
        "novelty": 1 - overlap,
    }


def finish(outfit: Outfit, closet: list[Item], request: OutfitRequest) -> Outfit:
    """Adds up to three accessories that are as dressy as the occasion, and no two that look alike."""
    goal = OCCASIONS[request.occasion].formality
    near = [i for i in closet if i["type"] == "accessory" and abs(_formality(i) - goal) <= 0.25]
    added: list[Item] = []
    for item in sorted(near, key=lambda i: (abs(_formality(i) - goal), i["id"])):
        vector = np.asarray(item.get("embedding") or [0.0], np.float32)
        twin = any(
            len(vector) == len(other.get("embedding") or [0.0])
            and float(vector @ np.asarray(other.get("embedding") or [0.0])) > 0.93
            for other in added
        )
        if not twin:
            added.append(item)
    return outfit + tuple(added[:3])


# --- The recommender -------------------------------------------------------------------------------


def recommend(
    request: OutfitRequest, closet: list[Item], taste: Taste | None = None, limit: int = 3, weights: Weights = Weights()
) -> list[Suggestion]:
    taste = taste or Taste()
    relevance = _affinity(closet, _request_vector(request)) if closet else {}
    liking = _affinity(closet, _taste_vector(closet, taste)) if closet else {}

    def slot(kinds: set[str], size: int) -> list[Item]:
        """The most relevant garments of a slot. Keeps the search small for very large closets."""
        found = [i for i in closet if i["type"] in kinds]
        goal = OCCASIONS[request.occasion].formality
        return sorted(found, key=lambda i: (abs(_formality(i) - goal) - relevance.get(i["id"], 0.5), i["id"]))[:size]

    bases: list[Outfit] = [(t, b) for t in slot(UPPER, 14) for b in slot({"bottom"}, 14)]
    bases += [(d,) for d in slot({"one_piece"}, 14)]
    coats: list[Outfit] = [(), *((c,) for c in slot({"outerwear"}, 6))]
    shoes: list[Outfit] = [(), *((s,) for s in slot({"footwear"}, 6))]
    owned = {i["type"] for i in closet} | ({"dress jacket"} if _dress_jacket(closet) else set())
    every = [b + c + s for b in bases for c in coats for s in shoes]
    allowed = [o for o in every if all(rule(o, request, owned) for rule in RULES.values())]
    # A closet too small for every rule still gets its best answer.
    candidates = allowed or every

    if request.occasion == "Formal Event":  # a dress code counts double
        weights = replace(weights, formality=weights.formality * 2)
    total = sum(vars(weights).values())
    ranked = []
    for outfit in candidates:
        parts = _score(outfit, request, relevance, liking, taste)
        ranked.append((sum(parts[k] * w for k, w in vars(weights).items()) / total, outfit, parts))
    ranked.sort(key=lambda r: (-r[0], [i["id"] for i in r[1]]))

    chosen: list[Suggestion] = []
    for score, outfit, parts in ranked:
        # Variety: every further suggestion changes the main garment of the ones before it.
        main = {i["id"] for i in outfit if i["type"] in UPPER | {"one_piece"}}
        if any(main & set(s.item_ids) for s in chosen):
            continue
        rounded = {k: round(v, 2) for k, v in parts.items()}
        outfit = finish(outfit, closet, request)
        chosen.append(Suggestion(outfit, round(score, 3), rounded, explain(outfit, request, parts)))
        if len(chosen) == limit:
            break
    return chosen


def _listing(items: list[Item]) -> str:
    # "Black Bow Tie" reads as "black bow tie", but a brand keeps its capitals.
    branded = [str(i.get("brand") or "unknown").lower() in i["name"].lower() for i in items]
    names = [i["name"] if b else i["name"].lower() for i, b in zip(items, branded, strict=True)]
    return _join(names)


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def explain(outfit: Outfit, request: OutfitRequest, parts: dict[str, float]) -> str:
    """A short answer to the user, from the signals that really decided."""
    _, palette = harmony(outfit)
    fits = []
    if parts["formality"] > 0.6:
        fits.append(f"right for {OCCASIONS[request.occasion].phrase}")
    if request.temperature_c is not None and parts["weather"] > 0.6:
        fits.append(f"comfortable at {request.temperature_c}°C")
    if parts["taste"] > 0.58:
        fits.append("close to the styles you like")
    reasons = f" It is {_join(fits)}." if fits else ""
    return f"Wear the {_listing(layer_order(list(outfit))[::-1])}. It has {palette}.{reasons}"
