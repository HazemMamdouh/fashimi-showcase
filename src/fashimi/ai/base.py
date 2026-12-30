"""The contract between the backend and any model, hosted or private.

The production app runs its own diffusion models for the avatar and the try-on. They are not part of
this repository. They sit behind `ImageModel`, exactly like the hosted models that replace them here.
"""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from PIL import Image
from pydantic import BaseModel, Field, field_validator

GarmentType = Literal[
    "top", "bottom", "one_piece", "outerwear", "loungewear", "innerwear", "footwear",
    "headwear", "accessory", "activewear", "sportswear", "swimwear", "uniform", "costume",
]  # fmt: skip
Weather = Literal["hot", "warm", "mild", "cold", "rainy"]


class ProviderError(Exception):
    """A model call failed or returned something unusable. Safe to retry."""


class NotConfigured(Exception):
    """No model is connected for this. The message tells the operator which setting is missing."""


class Refused(Exception):
    """A safety check refused the picture. Trying again would not help."""


class GarmentAnalysis(BaseModel):
    name: str = Field(max_length=80)
    type: GarmentType
    color: str = Field(max_length=60)
    color_hex: str = Field(pattern="^#[0-9a-f]{6}$")
    event: str = Field(max_length=40)
    style: str = Field(max_length=40)
    occasion: str = Field(max_length=40)
    weather: Weather
    brand: str = Field("unknown", max_length=60)
    description: str = Field(max_length=900)
    render_prompt: str = Field(max_length=1200)
    tags: list[str] = Field(default_factory=list, max_length=12)

    @field_validator("color_hex", mode="before")
    @classmethod
    def _lower(cls, value: Any) -> Any:
        return value.lower() if isinstance(value, str) else value


class PhotoCheck(BaseModel):
    """Whether a selfie or a full-length photo can be used."""

    rotate_clockwise: Literal[0, 90, 180, 270] = 0
    face_visible: bool
    appears_adult: bool


class GarmentCaption(BaseModel):
    item_id: int
    caption: str = Field(max_length=300)


class LookDirection(BaseModel):
    name: str = Field(max_length=60)
    pose: str = Field(max_length=300)
    style: str = Field(max_length=40)
    occasion: str = Field(max_length=40)
    garments: list[GarmentCaption]


class OutfitRequest(BaseModel):
    occasion: Literal[
        "Everyday", "Work / Office", "Party / Night Out", "Date",
        "Travel / Airport", "Gym / Active", "Formal Event",
    ] = "Everyday"  # fmt: skip
    mood: Literal["Confident", "Chill", "Bold", "Lazy / Low Effort", "Happy", "Moody / Dark", "Adventurous"] = "Chill"
    style_intention: Literal[
        "Trendy / Fashion-Forward", "Minimalist", "Statement / Attention-Grabbing", "Timeless / Classic",
        "Streetwear / Edgy", "Professional / Polished", "Comfy-Casual",
    ] = "Timeless / Classic"  # fmt: skip
    temperature_c: int | None = Field(None, ge=-40, le=60)


class Persona(BaseModel):
    style_archetypes: list[str] = Field(max_length=6)
    color_palette: list[str] = Field(max_length=8)
    fit_preferences: str = Field(max_length=300)
    wardrobe_gaps: list[str] = Field(max_length=6)


class ChatReply(BaseModel):
    reply: str = Field(max_length=2500)
    wants_outfit: bool
    outfit_request: OutfitRequest | None = None
    title: str = Field("", max_length=60)


class Trend(BaseModel):
    title: str = Field(max_length=80)
    summary: str = Field(max_length=400)
    tags: list[str] = Field(default_factory=list, max_length=8)


class StylistModel(Protocol):
    """Language and vision."""

    name: str

    def find_garments(self, photo: Image.Image) -> list[GarmentAnalysis]: ...
    def check_photo(self, photo: Image.Image) -> PhotoCheck: ...
    def direct_look(self, profile: dict[str, Any], items: list[dict[str, Any]]) -> LookDirection: ...
    def present_outfit(self, message: str, items: list[dict[str, Any]], rationale: str) -> str: ...
    def build_persona(self, profile: dict[str, Any], closet: list[dict[str, Any]], chat: list[str]) -> Persona: ...
    def chat(self, context: dict[str, Any], history: list[dict[str, str]], message: str, mode: str) -> ChatReply: ...
    def trends(self, region: str, season: str) -> list[Trend]: ...


@dataclass(frozen=True)
class Body:
    """Girths in centimetres, from the `body_measurements` SQL function."""

    gender: str
    height_cm: float
    weight_kg: float
    chest_cm: float
    waist_cm: float
    hip_cm: float
    inseam_cm: float
    sources: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class AvatarBrief:
    selfie: Image.Image
    body: Body
    full_body: Image.Image | None = None


@dataclass(frozen=True)
class TryOnBrief:
    avatar: Image.Image  # RGBA cut-out
    garments: list[tuple[dict[str, Any], Image.Image]]  # innermost layer first, RGBA cut-outs
    direction: LookDirection  # names the look and carries the pose


class ImageModel(Protocol):
    """Pixels. Every method returns the subject on plain white or on transparency.

    `render_garment` gets the original photo, which may show other garments too, and the description of the one to draw.
    """

    name: str

    def render_garment(self, photo: Image.Image, analysis: GarmentAnalysis) -> Image.Image: ...
    def render_avatar(self, brief: AvatarBrief) -> Image.Image: ...
    def render_try_on(self, brief: TryOnBrief) -> Image.Image: ...
