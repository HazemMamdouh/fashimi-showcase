"""Hosted models. The prompts and the validation are shared; a provider only supplies the transport."""

import base64
import io
import json
import logging
import re
from collections.abc import Callable
from typing import Any, TypeVar

from PIL import Image
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from ..config import Settings
from ..imaging.uploads import to_jpeg
from . import prompts
from .base import (
    AvatarBrief,
    ChatReply,
    GarmentAnalysis,
    LookDirection,
    Persona,
    PhotoCheck,
    ProviderError,
    Trend,
    TryOnBrief,
)

log = logging.getLogger(__name__)
T = TypeVar("T")


def parse_json(text: str) -> Any:
    """Reads JSON from a model answer, tolerating a Markdown fence around it."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    return json.loads(cleaned)


class HostedStylist:
    """Subclasses implement `_complete`."""

    name = "hosted"
    image_side = 1536  # the longest side of a photo sent to the model

    def _complete(self, prompt: str, images: list[bytes], schema: dict[str, Any] | None) -> str:
        raise NotImplementedError

    def _ask(self, prompt: str, schema: type[T] | Any, images: list[bytes] | None = None) -> T:
        """One question, one validated answer. A malformed answer gets one repair attempt."""
        adapter: TypeAdapter[T] = TypeAdapter(schema)
        shape = adapter.json_schema()
        full = f"{prompt}\n\nAnswer with JSON only, matching this schema:\n{json.dumps(shape)}"
        complaint = ""
        for _ in range(2):
            text = self._complete(full + complaint, images or [], shape)
            try:
                return adapter.validate_python(parse_json(text))
            except (ValueError, ValidationError) as exc:
                log.warning("%s returned invalid JSON: %s", self.name, str(exc)[:300])
                complaint = f"\n\nYour last answer was rejected: {str(exc)[:600]}\nReturn corrected JSON."
        raise ProviderError(f"{self.name} kept returning invalid data")

    def find_garments(self, photo: Image.Image) -> list[GarmentAnalysis]:
        class Answer(BaseModel):
            garments: list[GarmentAnalysis] = Field(max_length=12)

        return self._ask(prompts.GARMENTS, Answer, [to_jpeg(photo, self.image_side)]).garments

    def check_photo(self, photo: Image.Image) -> PhotoCheck:
        return self._ask(prompts.PHOTO_CHECK, PhotoCheck, [to_jpeg(photo, 768)])

    def direct_look(self, profile: dict[str, Any], items: list[dict[str, Any]]) -> LookDirection:
        return self._ask(prompts.look(profile, items), LookDirection)

    def present_outfit(self, message: str, items: list[dict[str, Any]], rationale: str) -> str:
        return self._complete(prompts.present(message, items, rationale), [], None).strip()[:1500]

    def build_persona(self, profile: dict[str, Any], closet: list[dict[str, Any]], chat: list[str]) -> Persona:
        return self._ask(prompts.persona(profile, closet, chat), Persona)

    def chat(self, context: dict[str, Any], history: list[dict[str, str]], message: str, mode: str) -> ChatReply:
        return self._ask(prompts.chat(context, history, message, mode), ChatReply)

    def trends(self, region: str, season: str) -> list[Trend]:
        class Answer(BaseModel):
            trends: list[Trend] = Field(max_length=12)

        return self._ask(prompts.trends(region, season), Answer).trends


class HostedImages:
    """Subclasses implement `_generate`."""

    name = "hosted"

    def _generate(self, prompt: str, images: list[bytes], portrait: bool) -> bytes:
        raise NotImplementedError

    def _render(self, prompt: str, images: list[Image.Image], portrait: bool = True) -> Image.Image:
        data = self._generate(prompt, [_png_on_white(i) for i in images], portrait)
        try:
            result = Image.open(io.BytesIO(data))
            result.load()
            return result
        except OSError as exc:
            raise ProviderError(f"{self.name} returned an unreadable image") from exc

    def render_garment(self, photo: Image.Image, analysis: GarmentAnalysis) -> Image.Image:
        return self._render(prompts.garment_image(analysis), [photo], portrait=False)

    def render_avatar(self, brief: AvatarBrief) -> Image.Image:
        references = [brief.selfie] + ([brief.full_body] if brief.full_body else [])
        return self._render(prompts.avatar_image(brief), references)

    def render_try_on(self, brief: TryOnBrief) -> Image.Image:
        captions = {g.item_id: g.caption for g in brief.direction.garments}
        lines = [captions.get(item["id"], item["name"]) for item, _ in brief.garments]
        return self._render(
            prompts.try_on_image(brief.direction, lines), [brief.avatar] + [image for _, image in brief.garments]
        )


def _png_on_white(image: Image.Image, longest: int = 1536) -> bytes:
    rgba = image.convert("RGBA")
    rgba.thumbnail((longest, longest), Image.Resampling.LANCZOS)
    flat = Image.new("RGB", rgba.size, "white")
    flat.paste(rgba, mask=rgba.getchannel("A"))
    buffer = io.BytesIO()
    flat.save(buffer, "PNG")
    return buffer.getvalue()


def _guard(name: str, call: Callable[[], T]) -> T:
    """Turns any SDK error into one retryable type, without leaking request details."""
    try:
        return call()
    except ProviderError:
        raise
    except Exception as exc:
        raise ProviderError(f"{name}: {type(exc).__name__}: {str(exc)[:200]}") from exc


# --- OpenAI ----------------------------------------------------------------------------------------


def _openai(settings: Settings) -> Any:
    from openai import OpenAI

    return OpenAI(
        api_key=settings.openai_api_key.get_secret_value(), timeout=settings.ai_timeout_seconds, max_retries=0
    )


class OpenAIStylist(HostedStylist):
    name = "openai"

    def __init__(self, settings: Settings, client: Any = None) -> None:
        self.client, self.model = client or _openai(settings), settings.openai_text_model

    def _complete(self, prompt: str, images: list[bytes], schema: dict[str, Any] | None) -> str:
        content: list[dict[str, Any]] = [{"type": "input_text", "text": prompt}]
        for image in images:
            data = base64.b64encode(image).decode()
            content.append({"type": "input_image", "image_url": f"data:image/jpeg;base64,{data}", "detail": "auto"})
        extra = {"text": {"format": {"type": "json_object"}}} if schema else {}
        response = _guard(
            self.name,
            lambda: self.client.responses.create(
                model=self.model,
                instructions=prompts.STYLIST,
                input=[{"role": "user", "content": content}],
                store=False,  # the conversation lives in our database, not at the provider
                **extra,
            ),
        )
        return response.output_text


class OpenAIImages(HostedImages):
    name = "openai"

    def __init__(self, settings: Settings, client: Any = None) -> None:
        self.client, self.model = client or _openai(settings), settings.openai_image_model

    def _generate(self, prompt: str, images: list[bytes], portrait: bool) -> bytes:
        files = [(f"image_{i}.png", data, "image/png") for i, data in enumerate(images)]
        size = "1024x1536" if portrait else "1024x1024"
        response = _guard(
            self.name, lambda: self.client.images.edit(model=self.model, image=files, prompt=prompt, size=size)
        )
        if not response.data or not response.data[0].b64_json:
            raise ProviderError("openai returned no image")
        return base64.b64decode(response.data[0].b64_json)


# --- Gemini ----------------------------------------------------------------------------------------


def _gemini(settings: Settings) -> Any:
    from google import genai
    from google.genai import types

    return genai.Client(
        api_key=settings.gemini_api_key.get_secret_value(),
        http_options=types.HttpOptions(timeout=settings.ai_timeout_seconds * 1000),
    )


class GeminiStylist(HostedStylist):
    name = "gemini"

    def __init__(self, settings: Settings, client: Any = None) -> None:
        self.client, self.model = client or _gemini(settings), settings.gemini_text_model

    def _complete(self, prompt: str, images: list[bytes], schema: dict[str, Any] | None) -> str:
        from google.genai import types

        contents: list[Any] = [types.Part.from_bytes(data=i, mime_type="image/jpeg") for i in images]
        contents.append(types.Part.from_text(text=prompt))
        config = types.GenerateContentConfig(
            system_instruction=prompts.STYLIST, response_mime_type="application/json" if schema else None
        )
        response = _guard(
            self.name,
            lambda: self.client.models.generate_content(model=self.model, contents=contents, config=config),
        )
        if not response.text:
            raise ProviderError("gemini returned no text")
        return response.text


class GeminiImages(HostedImages):
    name = "gemini"

    def __init__(self, settings: Settings, client: Any = None) -> None:
        self.client, self.model = client or _gemini(settings), settings.gemini_image_model

    def _generate(self, prompt: str, images: list[bytes], portrait: bool) -> bytes:
        from google.genai import types

        contents: list[Any] = [types.Part.from_bytes(data=i, mime_type="image/png") for i in images]
        contents.append(types.Part.from_text(text=prompt))
        config = types.GenerateContentConfig(
            response_modalities=["TEXT", "IMAGE"],
            image_config=types.ImageConfig(aspect_ratio="2:3" if portrait else "1:1", image_size="2K"),
        )
        response = _guard(
            self.name,
            lambda: self.client.models.generate_content(model=self.model, contents=contents, config=config),
        )
        for candidate in response.candidates or []:
            for part in (candidate.content.parts if candidate.content else None) or []:
                if part.inline_data and part.inline_data.data:
                    return part.inline_data.data
        raise ProviderError("gemini returned no image")
