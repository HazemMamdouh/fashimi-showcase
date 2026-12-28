"""Chooses the models from the configuration. Each kind of picture can have its own."""

from functools import lru_cache
from typing import Literal

from ..config import Settings, get_settings
from .base import ImageModel, NotConfigured, StylistModel

Task = Literal["garment", "avatar", "try_on"]
# Used when a provider is set to "auto": the first one with a key.
PREFERRED = {
    "stylist": ("openai", "gemini"),
    "garment": ("openai", "gemini"),
    "avatar": ("gemini", "openai"),
    "try_on": ("gemini", "openai"),
}


def _choose(settings: Settings, job: str) -> str:
    keys = {"openai": settings.openai_api_key.get_secret_value(), "gemini": settings.gemini_api_key.get_secret_value()}
    choice: str = getattr(settings, f"{job}_provider")
    if choice == "auto":
        choice = next((p for p in PREFERRED[job] if keys[p]), "")
        if not choice:
            raise NotConfigured("No AI model is connected. Set FASHIMI_OPENAI_API_KEY or FASHIMI_GEMINI_API_KEY.")
    if choice in keys and not keys[choice]:
        raise NotConfigured(
            f"Set FASHIMI_{choice.upper()}_API_KEY: it is needed for the {job.replace('_', '-')} model."
        )
    return choice


@lru_cache
def get_stylist() -> StylistModel:
    from .hosted import GeminiStylist, OpenAIStylist

    settings = get_settings()
    return OpenAIStylist(settings) if _choose(settings, "stylist") == "openai" else GeminiStylist(settings)


@lru_cache
def get_image_model(task: Task) -> ImageModel:
    from .hosted import GeminiImages, OpenAIImages

    settings = get_settings()
    choice = _choose(settings, task)
    if choice == "inhouse":
        from .inhouse import load

        return load(settings.inhouse_model)
    return OpenAIImages(settings) if choice == "openai" else GeminiImages(settings)


def describe() -> dict[str, str | None]:
    """Which model does what. None where a key is missing."""
    found: dict[str, str | None] = {}
    for job in PREFERRED:
        try:
            model = get_stylist() if job == "stylist" else get_image_model(job)  # type: ignore[arg-type]
            found[job] = getattr(model, "model", model.name)
        except NotConfigured:
            found[job] = None
    return found
