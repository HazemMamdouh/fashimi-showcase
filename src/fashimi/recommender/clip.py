"""Marqo FashionCLIP (Apache-2.0): pictures of clothes and sentences about clothes in one vector space."""

from functools import lru_cache
from typing import Any

import numpy as np
from PIL import Image

from . import weights

MEAN = np.array([0.48145466, 0.4578275, 0.40821073], np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], np.float32)
CONTEXT, START, END = 77, 49406, 49407
Vector = np.ndarray[Any, np.dtype[np.float32]]


def _unit(v: Vector) -> Vector:
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


@lru_cache
def _tokenizer() -> Any:
    from tokenizers import Tokenizer

    return Tokenizer.from_file(str(weights.path("clip_tokenizer")))


def _token_ids(text: str) -> list[int]:
    """CLIP's fixed context: start, words, end, then zeros. Cut by hand, so no tokenizer setting matters."""
    ids = [i for i in _tokenizer().encode(text).ids if i not in (START, END)]
    ids = [START, *ids[: CONTEXT - 2], END]
    return ids + [0] * (CONTEXT - len(ids))


@lru_cache(maxsize=512)
def embed_texts(texts: tuple[str, ...]) -> Vector:
    ids = np.array([_token_ids(t) for t in texts], np.int64)
    session = weights.session("clip_text")
    parts = [session.run(None, {"input_ids": row[None]})[0] for row in ids]
    return _unit(np.concatenate(parts).astype(np.float32))


def embed_image(cutout: Image.Image) -> Vector:
    """The garment on white, padded to a square so that long coats are not cropped."""
    rgba = cutout.convert("RGBA")
    box = rgba.getchannel("A").getbbox()
    rgba = rgba.crop(box) if box else rgba
    side = round(max(rgba.size) * 1.08)
    canvas = Image.new("RGB", (side, side), "white")
    canvas.paste(rgba, ((side - rgba.width) // 2, (side - rgba.height) // 2), rgba)
    pixels = np.asarray(canvas.resize((224, 224), Image.Resampling.BICUBIC), np.float32) / 255
    batch = ((pixels - MEAN) / STD).transpose(2, 0, 1)[None]
    return _unit(weights.session("clip_vision").run(None, {"pixel_values": batch})[0][0].astype(np.float32))


def _softmax(scores: Vector, labels: tuple[str, ...]) -> dict[str, float]:
    odds = np.exp(100 * (scores - scores.max()))
    return dict(zip(labels, (odds / odds.sum()).tolist(), strict=True))


def classify(image: Vector, labels: tuple[str, ...], template: str = "a photo of a {}") -> dict[str, float]:
    """Zero-shot probabilities over the labels."""
    return _softmax(embed_texts(tuple(template.format(label) for label in labels)) @ image, labels)
