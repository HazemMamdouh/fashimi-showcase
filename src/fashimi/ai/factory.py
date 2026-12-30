"""Chooses the models from the configuration. Each kind of picture can have its own."""

from functools import lru_cache
from typing import Literal

from ..config import Settings, get_settings
from .base import ImageModel, NotConfigured, StylistModel

Task = Literal["garment", "avatar", "try_on"]
# Used when a provider is set to "auto": the first one that is connected. Your own GPU comes first.
PREFERRED = {
    "stylist": ("open", "openai", "gemini"),
    "garment": ("open", "openai", "gemini"),
    "avatar": ("open", "gemini", "openai"),
    "try_on": ("open", "gemini", "openai"),
}
NEEDS = {"openai": "FASHIMI_OPENAI_API_KEY", "gemini": "FASHIMI_GEMINI_API_KEY"}


def _choose(settings: Settings, job: str) -> str:
    connected = {
        "open": settings.open_text_url if job == "stylist" else settings.open_image_url,
        "openai": settings.openai_api_key.get_secret_value(),
        "gemini": settings.gemini_api_key.get_secret_value(),
    }
    choice: str = getattr(settings, f"{job}_provider")
    if choice == "auto":
        choice = next((p for p in PREFERRED[job] if connected[p]), "")
        if not choice:
            raise NotConfigured(
                "No AI model is connected. Set FASHIMI_OPENAI_API_KEY or FASHIMI_GEMINI_API_KEY, "
                "or run the open models on a GPU (see docs/open-models.md)."
            )
    if choice in connected and not connected[choice]:
        setting = NEEDS.get(choice) or f"FASHIMI_OPEN_{'TEXT' if job == 'stylist' else 'IMAGE'}_URL"
        raise NotConfigured(f"Set {setting}: it is needed for the {job.replace('_', '-')} model.")
    return choice


@lru_cache
def get_stylist() -> StylistModel:
    from .hosted import GeminiStylist, OpenAIStylist

    settings = get_settings()
    choice = _choose(settings, "stylist")
    if choice == "open":
        from .open_models import OpenStylist

        return OpenStylist(settings)
    return OpenAIStylist(settings) if choice == "openai" else GeminiStylist(settings)


@lru_cache
def get_image_model(task: Task) -> ImageModel:
    from .hosted import GeminiImages, OpenAIImages

    settings = get_settings()
    choice = _choose(settings, task)
    if choice == "inhouse":
        from .inhouse import load

        return load(settings.inhouse_model)
    if choice == "open":
        from .open_models import OpenImages

        return OpenImages(settings)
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
