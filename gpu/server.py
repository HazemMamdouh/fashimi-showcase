"""The image server: three tasks, one GPU, one picture at a time.

pip install -r gpu/requirements.txt
python gpu/server.py                 # http://127.0.0.1:8100
"""

import io
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from typing import Annotated, Any

import prompts
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from PIL import Image
from pydantic import TypeAdapter, ValidationError
from safety import Checker, Refused

log = logging.getLogger("fashimi.gpu")
MAX_REFERENCES = 4  # what klein was trained for
TASK: TypeAdapter[Any] = TypeAdapter(prompts.Task)


def open_picture(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    if image.width * image.height > 24_000_000:
        raise ValueError("too large")
    return image.convert("RGB")


def sheet(images: list[Image.Image]) -> Image.Image:
    """Several small garments side by side in one picture."""
    side = 640
    canvas = Image.new("RGB", (side * len(images), side), "white")
    for n, image in enumerate(images):
        fitted = image.copy()
        fitted.thumbnail((side - 40, side - 40), Image.Resampling.LANCZOS)
        canvas.paste(fitted, (n * side + (side - fitted.width) // 2, (side - fitted.height) // 2))
    return canvas


def plan(task: Any, images: list[Image.Image]) -> tuple[str, list[Image.Image]]:
    """The prompt and the reference pictures for one task."""
    if task.task != "try_on":
        if len(images) != 1:
            raise HTTPException(422, "This task takes one picture.")
        return (prompts.garment if task.task == "garment" else prompts.avatar)(task), images
    if task.pose not in prompts.POSES:
        raise HTTPException(422, "Unknown pose.")
    if len(images) != len(task.garments) + 1:
        raise HTTPException(422, "Send the avatar and one picture per garment.")
    if len(images) <= MAX_REFERENCES:
        return prompts.try_on(task, None), images
    # The large garments keep a picture of their own. The rest share the last one.
    size = {"one_piece": 0, "top": 1, "outerwear": 2, "bottom": 3}
    ranked = sorted(zip(task.garments, images[1:], strict=True), key=lambda pair: size.get(pair[0], 9))
    own = MAX_REFERENCES - 2
    task = task.model_copy(update={"garments": [kind for kind, _ in ranked]})
    pictures = [picture for _, picture in ranked]
    return prompts.try_on(task, own), [images[0], *pictures[:own], sheet(pictures[own:])]


def create_app(flux: Any = None, checker: Any = None) -> FastAPI:
    ready: dict[str, Any] = {"flux": flux, "checker": checker}
    gpu = threading.Lock()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> Any:
        if ready["flux"] is None:
            from flux import Flux

            ready["checker"] = Checker()
            ready["flux"] = Flux()
        yield

    app = FastAPI(title="Fashimi image server", lifespan=lifespan)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "model": "FLUX.2 klein 4B", "mode": ready["flux"].mode}

    @app.post("/render", response_class=Response)
    def render(
        task: Annotated[str, Form()], images: Annotated[list[UploadFile], File()], seed: Annotated[int, Form(ge=0)] = 0
    ) -> Response:
        try:
            wanted = TASK.validate_python(json.loads(task))
            pictures = [open_picture(i.file.read()) for i in images]
        except (ValidationError, ValueError, OSError) as exc:
            raise HTTPException(422, f"The request is not valid: {str(exc)[:300]}") from exc
        prompt, references = plan(wanted, pictures)
        started = time.perf_counter()
        try:
            for picture in pictures:
                ready["checker"].check(picture)
            with gpu:
                result = ready["flux"].draw(prompt, references, wanted.task != "garment", seed)
            ready["checker"].check(result)
        except Refused as exc:
            raise HTTPException(403, str(exc)) from exc
        log.info("%s with %d references in %.1f s", wanted.task, len(references), time.perf_counter() - started)
        buffer = io.BytesIO()
        result.save(buffer, "PNG")
        return Response(buffer.getvalue(), media_type="image/png")

    return app


if __name__ == "__main__":
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    uvicorn.run(create_app(), host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8100")))
