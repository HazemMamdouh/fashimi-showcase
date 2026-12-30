"""Stand-ins for the hosted models. Pictures are plain shapes made in memory; no photo is stored in the repository.

A test "photo" is a stack of coloured bands. The fake vision model reads each band back as one garment.
"""

import io

from PIL import Image, ImageDraw

from fashimi.ai.base import (
    ChatReply,
    GarmentAnalysis,
    GarmentCaption,
    LookDirection,
    OutfitRequest,
    Persona,
    PhotoCheck,
)

GARMENTS = {
    "tee": ("White tee", "top", (236, 236, 230)),
    "shirt": ("Blue shirt", "top", (120, 170, 220)),
    "jeans": ("Navy jeans", "bottom", (40, 60, 110)),
    "chinos": ("Olive chinos", "bottom", (120, 124, 70)),
    "blazer": ("Navy blazer", "outerwear", (20, 24, 60)),
    "sneakers": ("Red sneakers", "footwear", (200, 40, 40)),
    "dress": ("Green dress", "one_piece", (20, 130, 80)),
}
FACE = (210, 160, 130)


def photo(*names):
    image = Image.new("RGB", (240, 80 * max(1, len(names))), "white")
    for i, name in enumerate(names):
        ImageDraw.Draw(image).rectangle(
            (20, i * 80 + 10, 220, i * 80 + 70), fill=FACE if name == "face" else GARMENTS[name][2]
        )
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def _near(a, b):
    return all(abs(x - y) < 12 for x, y in zip(a, b, strict=True))


def _bands(image):
    return [image.getpixel((image.width // 2, y)) for y in range(image.width // 6, image.height, image.width // 3)]


class FakeStylist:
    name = "fake"

    def find_garments(self, photo):
        found = [g for band in _bands(photo) for g in GARMENTS.values() if _near(band, g[2])]
        return [
            GarmentAnalysis(
                name=name, type=kind, color=name.split()[0].lower(), color_hex="#{:02x}{:02x}{:02x}".format(*rgb),
                event="casual", style="minimalist", occasion="everyday", weather="mild",
                description=f"{name}, straight cut.", render_prompt=name, tags=[],
            )
            for name, kind, rgb in found
        ]  # fmt: skip

    def check_photo(self, photo):
        return PhotoCheck(face_visible=_near(_bands(photo)[0], FACE), appears_adult=True)

    def direct_look(self, profile, items):
        captions = [GarmentCaption(item_id=i["id"], caption=i["name"]) for i in items]
        return LookDirection(name="Calm look", pose="standing relaxed", style="s", occasion="o", garments=captions)

    def present_outfit(self, message, items, rationale):
        return "Wear " + ", ".join(i["name"] for i in items)

    def build_persona(self, profile, closet, chat):
        return Persona(style_archetypes=[], color_palette=[], fit_preferences="", wardrobe_gaps=[])

    def chat(self, context, history, message, mode):
        wants = "wear" in message
        request = OutfitRequest(occasion="Work / Office", temperature_c=10) if wants else None
        return ChatReply(
            reply=f"{len(history)} earlier messages", wants_outfit=wants, outfit_request=request, title="Test"
        )

    def trends(self, region, season):
        return []


class FakeImages:
    name = "fake"
    calls: list = []

    def _draw(self, colour):
        image = Image.new("RGB", (256, 384), "white")
        ImageDraw.Draw(image).rectangle((60, 40, 196, 340), fill=colour)
        return image

    def render_garment(self, photo, analysis):
        self.calls.append(("garment", photo.size, analysis.name))
        return self._draw(analysis.color_hex)

    def render_avatar(self, brief):
        self.calls.append(("avatar", brief.selfie.size, brief.body))
        return self._draw("#8090a0")

    def render_try_on(self, brief):
        self.calls.append(("try_on", len(brief.garments), brief.direction.pose))
        return self._draw("#607080")
