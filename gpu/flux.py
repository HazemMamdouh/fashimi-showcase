"""FLUX.2 klein 4B (Apache-2.0), loaded to fit the GPU next to the vision model.

| FLUX_MODE  | Text encoder | Transformer | For                     |
|------------|--------------|-------------|-------------------------|
| `small`    | 4-bit        | 4-bit       | 16 GB, such as a T4     |
| `balanced` | 4-bit        | bf16        | 24 GB, such as an A10   |
| `full`     | bf16         | bf16        | more, or no other model |
"""

import logging
import os
from typing import Any

import torch
from PIL import Image

log = logging.getLogger("fashimi.gpu")
MODEL = "black-forest-labs/FLUX.2-klein-4B"
REVISION = "e7b7dc27f91deacad38e78976d1f2b499d76a294"
# Longest budget in pixels: of the result, and of each reference picture.
BUDGET = {"small": (768 * 1152, 640 * 960), "balanced": (1024 * 1536, 832 * 1248), "full": (1024 * 1536, 832 * 1248)}


def choose_mode() -> str:
    wanted = os.environ.get("FLUX_MODE", "auto")
    if wanted in BUDGET:
        return wanted
    if wanted != "auto":
        raise SystemExit(f"FLUX_MODE must be auto, {', '.join(BUDGET)}")
    memory = torch.cuda.get_device_properties(0).total_memory / 2**30
    return "balanced" if memory > 20 else "small"


class Flux:
    def __init__(self) -> None:
        if not torch.cuda.is_available() and os.environ.get("FLUX_ALLOW_CPU") != "1":
            raise SystemExit("No NVIDIA GPU found. Check `nvidia-smi`, and that torch was installed with CUDA.")
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.mode = choose_mode()
        self.pipe: Any = self._load()
        log.info("FLUX.2 klein 4B is ready, mode %s", self.mode)

    def _load(self) -> Any:
        from diffusers import BitsAndBytesConfig as DiffusersQuant
        from diffusers import Flux2KleinPipeline, Flux2Transformer2DModel
        from transformers import AutoModelForCausalLM
        from transformers import BitsAndBytesConfig as TransformersQuant

        four_bit = {"load_in_4bit": True, "bnb_4bit_quant_type": "nf4", "bnb_4bit_compute_dtype": torch.bfloat16}
        common = {"revision": REVISION, "torch_dtype": torch.bfloat16}
        ready: dict[str, Any] = {}
        # One after the other, straight to the GPU: a free Colab machine has little memory of its own.
        if self.mode in ("small", "balanced"):
            ready["text_encoder"] = AutoModelForCausalLM.from_pretrained(
                MODEL, subfolder="text_encoder", quantization_config=TransformersQuant(**four_bit),
                device_map={"": self.device}, **common,
            )  # fmt: skip
        if self.mode == "small":
            ready["transformer"] = Flux2Transformer2DModel.from_pretrained(
                MODEL, subfolder="transformer", quantization_config=DiffusersQuant(**four_bit),
                device_map={"": self.device}, **common,
            )  # fmt: skip
        pipe = Flux2KleinPipeline.from_pretrained(MODEL, **ready, **common)
        for name in ("text_encoder", "transformer", "vae"):
            if name not in ready:
                getattr(pipe, name).to(self.device)
        if self.mode != "full":
            pipe.vae.enable_tiling()  # decoding a tall picture in one go is the highest peak
        pipe.set_progress_bar_config(disable=True)
        return pipe

    def draw(self, prompt: str, references: list[Image.Image], portrait: bool, seed: int) -> Image.Image:
        size, limit = BUDGET[self.mode]
        try:
            return self._draw(prompt, references, portrait, seed, size, limit)
        except torch.cuda.OutOfMemoryError:
            log.warning("out of GPU memory, trying once more at half the size")
            torch.cuda.empty_cache()
            return self._draw(prompt, references, portrait, seed, size // 2, limit // 2)
        finally:
            if self.device == "cuda":
                log.info("peak GPU memory of FLUX: %.1f GB", torch.cuda.max_memory_allocated() / 1e9)
                torch.cuda.empty_cache()  # leave room for the vision model on the same GPU

    def _draw(
        self, prompt: str, references: list[Image.Image], portrait: bool, seed: int, size: int, limit: int
    ) -> Image.Image:
        width, height = shape(size, 2 / 3 if portrait else 1)
        with torch.inference_mode():
            return self.pipe(
                prompt=prompt,
                image=[shrink(r, limit) for r in references],
                width=width,
                height=height,
                num_inference_steps=4,  # klein is distilled to four steps
                guidance_scale=1.0,
                generator=torch.Generator("cpu").manual_seed(seed),
            ).images[0]


def shape(pixels: int, ratio: float) -> tuple[int, int]:
    """Width and height for a pixel budget, in multiples of 16."""
    height = (pixels / ratio) ** 0.5
    return int(height * ratio / 16 + 0.01) * 16, int(height / 16 + 0.01) * 16


def shrink(image: Image.Image, pixels: int) -> Image.Image:
    scale = (pixels / (image.width * image.height)) ** 0.5
    if scale >= 1:
        return image
    return image.resize((int(image.width * scale), int(image.height * scale)), Image.Resampling.LANCZOS)
