"""Open models on your own GPU: Qwen3-VL for language and vision, FLUX.2 klein for pictures. No API key.

Qwen runs in Ollama, or in anything else that speaks the OpenAI chat API, such as vLLM. FLUX runs in the small
server in `gpu/`. That server takes tasks instead of prompts, because a self-hosted model has no provider that refuses
misuse: fixed poses, a plain studio, dressed people, and a nudity check on every picture.
"""

import base64
import io
import json
import re
from typing import Any, Literal

import httpx
from PIL import Image
from pydantic import BaseModel, Field

from ..config import Settings
from ..imaging.uploads import to_jpeg
from ..recommender import poses
from . import prompts
from .base import AvatarBrief, GarmentAnalysis, PhotoCheck, ProviderError, Refused, TryOnBrief, Weather
from .hosted import HostedStylist, _guard, _png_on_white

DROPPED = {"minLength", "pattern", "title", "default", "description"}
LONGEST = 900  # characters. Without a limit a small model can repeat itself until the time is up.


def grammar(schema: Any) -> Any:
    if isinstance(schema, list):
        return [grammar(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    slim = {k: grammar(v) for k, v in schema.items() if k not in DROPPED or isinstance(v, dict)}
    if isinstance(slim.get("maxLength"), int):
        slim["maxLength"] = min(slim["maxLength"], LONGEST)
    if "properties" in slim:
        slim["required"] = list(slim["properties"])  # small models skip optional fields
        slim["additionalProperties"] = False
    return slim


class SeenGarment(BaseModel):
    """What a small model is asked about each garment. FLUX draws from the photo, so no drawing instruction."""

    name: str = Field(max_length=50)
    # Without the overlapping kinds: "activewear" says nothing about top or bottom.
    type: Literal[
        "top", "bottom", "one_piece", "outerwear", "footwear", "headwear", "accessory", "innerwear", "swimwear"
    ]
    color: str = Field(max_length=40)
    color_hex: str = Field(max_length=7)
    pattern_and_details: str = Field(max_length=160)
    description: str = Field(max_length=240)
    event: str = Field(max_length=30)
    style: str = Field(max_length=30)
    occasion: str = Field(max_length=30)
    weather: Weather
    brand: str = Field(max_length=40)

    def analysis(self) -> GarmentAnalysis:
        digits = self.color_hex.lower().lstrip("#")
        details = self.pattern_and_details.strip().rstrip(".")
        fields = self.model_dump(exclude={"pattern_and_details"})
        fields["name"] = self.name[:1].upper() + self.name[1:]
        fields["color_hex"] = f"#{digits}" if re.fullmatch("[0-9a-f]{6}", digits) else "#808080"
        fields["description"] = f"{self.description.strip()} {details}.".strip() if details else self.description
        return GarmentAnalysis(**fields, render_prompt=details)


class SeenPhoto(BaseModel):
    garments: list[SeenGarment] = Field(max_length=8)


class SingleItem(BaseModel):
    is_wearable: bool
    item: SeenGarment


class OpenStylist(HostedStylist):
    name = "qwen"
    image_side = 1280

    def __init__(self, settings: Settings, client: Any = None) -> None:
        from openai import OpenAI

        self.client = client or OpenAI(
            base_url=settings.open_text_url, api_key="unused", timeout=settings.open_timeout_seconds, max_retries=0
        )
        self.model = settings.open_text_model

    def find_garments(self, photo: Image.Image) -> list[GarmentAnalysis]:
        seen = self._ask(prompts.GARMENTS_SHORT, SeenPhoto, [to_jpeg(photo, self.image_side)])
        if not seen.garments:
            # Asked for a list, a small model often overlooks a photo of one pair of shoes. Asked directly, it sees them.
            single = self._ask(prompts.GARMENT_SINGLE, SingleItem, [to_jpeg(photo, self.image_side)])
            return [single.item.analysis()] if single.is_wearable else []
        return [g.analysis() for g in seen.garments]

    def check_photo(self, photo: Image.Image) -> PhotoCheck:
        """Small models often call an upright photo turned, so only the EXIF direction counts here."""
        return super().check_photo(photo).model_copy(update={"rotate_clockwise": 0})

    def _complete(self, prompt: str, images: list[bytes], schema: dict[str, Any] | None) -> str:
        content: list[dict[str, Any]] = [
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64.b64encode(i).decode()}"}}
            for i in images
        ]
        content.append({"type": "text", "text": prompt})
        extra: dict[str, Any] = {}
        if schema:
            extra["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "answer", "strict": True, "schema": grammar(schema)},
            }
        response = _guard(
            self.name,
            lambda: self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": prompts.STYLIST}, {"role": "user", "content": content}],
                temperature=0.2,
                max_tokens=3000,
                **extra,
            ),
        )
        text = response.choices[0].message.content if response.choices else None
        if not text:
            raise ProviderError("qwen returned no text")
        return str(text)


class OpenImages:
    name = "flux"
    model = "FLUX.2 klein 4B"
    fixed_poses = True
    not_worn = ("innerwear", "swimwear")

    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        self.client = client or httpx.Client(base_url=settings.open_image_url, timeout=settings.open_timeout_seconds)

    def _render(self, task: dict[str, Any], images: list[Image.Image]) -> Image.Image:
        files = [("images", (f"{n}.png", _png_on_white(i), "image/png")) for n, i in enumerate(images)]
        response = _guard(self.name, lambda: self.client.post("/render", data={"task": json.dumps(task)}, files=files))
        if response.status_code == 403:
            raise Refused("The safety check refused this picture.")
        if response.status_code != 200:
            raise ProviderError(f"flux: HTTP {response.status_code}: {response.text[:200]}")
        image = Image.open(io.BytesIO(response.content))
        image.load()
        return image

    def render_garment(self, photo: Image.Image, analysis: GarmentAnalysis) -> Image.Image:
        task = {"task": "garment", "name": analysis.name, "description": analysis.description}
        return self._render({**task, "footwear": analysis.type == "footwear"}, [photo])

    def render_avatar(self, brief: AvatarBrief) -> Image.Image:
        """From the selfie alone: one reference keeps the face closest."""
        body = brief.body
        gender = body.gender if body.gender in ("female", "male") else "other"
        task = {"task": "avatar", "gender": gender, "height_cm": body.height_cm, "weight_kg": body.weight_kg}
        return self._render(task, [brief.selfie])

    def render_try_on(self, brief: TryOnBrief) -> Image.Image:
        known = {p.instruction: p.id for p in poses.POSES}
        pose = known.get(brief.direction.pose) or poses.suggest(brief.direction.occasion).id
        task = {"task": "try_on", "pose": pose, "garments": [item["type"] for item, _ in brief.garments]}
        return self._render(task, [brief.avatar, *(picture for _, picture in brief.garments)])
