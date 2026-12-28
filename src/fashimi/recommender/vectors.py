"""What the recommender stores about a garment picture: its place in style space and how formal it is."""

from PIL import Image

from . import clip
from .vocabulary import FORMALITY


def vectorise(picture: Image.Image, garment_type: str) -> tuple[list[float], float]:
    vector = clip.embed_image(picture)
    known = FORMALITY.get(garment_type)
    if not known:
        return vector.tolist(), 0.4
    odds = clip.classify(vector, tuple(known))
    return vector.tolist(), round(sum(p * known[kind] for kind, p in odds.items()), 3)
