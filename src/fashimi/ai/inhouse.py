"""The seam for private image models. The production models are not part of this repository.

In production two in-house diffusion models serve `render_avatar` and `render_try_on`. To plug private
models in without committing them, install them as their own package, let a class implement `ImageModel`
from `base.py`, and name it in the environment:

    FASHIMI_AVATAR_PROVIDER=inhouse
    FASHIMI_TRY_ON_PROVIDER=inhouse
    FASHIMI_INHOUSE_MODEL=my_private_package:ImageModels

Nothing else in the backend changes: quotas, jobs, storage and the API do not know who drew the pixels.
"""

from importlib import import_module

from .base import ImageModel, NotConfigured


def load(target: str) -> ImageModel:
    module, _, name = target.partition(":")
    if not name:
        raise NotConfigured("Set FASHIMI_INHOUSE_MODEL to package.module:ClassName.")
    model: ImageModel = getattr(import_module(module), name)()
    return model
