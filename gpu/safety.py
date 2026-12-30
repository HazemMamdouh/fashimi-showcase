"""Refuses nudity, in what comes in and in what goes out. There is no setting that turns this off.

A full-length figure is small in the frame, so the picture is also checked in parts. If the check cannot run, the
server does not start, and an error during a check refuses the picture.
"""

from typing import Any

from PIL import Image, ImageChops

MODEL = "Falconsai/nsfw_image_detection"
REVISION = "96cb0d0342c7afb80cab76ecc58b265fa44da256"
LIMIT = 0.7


class Refused(Exception):
    pass


class Checker:
    def __init__(self) -> None:
        from transformers import pipeline

        self.classify: Any = pipeline("image-classification", model=MODEL, revision=REVISION, device="cpu")

    def score(self, image: Image.Image) -> float:
        answers = self.classify(parts(image))
        return max(entry["score"] for answer in answers for entry in answer if entry["label"] == "nsfw")

    def check(self, image: Image.Image) -> None:
        if not self.score(image) < LIMIT:
            raise Refused("The safety check refused this picture.")


def parts(image: Image.Image) -> list[Image.Image]:
    """The picture without its empty border, and its upper and lower part when it is tall."""
    rgb = image.convert("RGB")
    box = (
        ImageChops.difference(rgb, Image.new("RGB", rgb.size, "white"))
        .convert("L")
        .point(lambda v: 255 * (v > 16))
        .getbbox()
    )
    rgb = rgb.crop(box) if box else rgb
    width, height = rgb.size
    if height < width * 1.4:
        return [rgb]
    return [rgb, rgb.crop((0, 0, width, height * 6 // 10)), rgb.crop((0, height * 4 // 10, width, height))]
