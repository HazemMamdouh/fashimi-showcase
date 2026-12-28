"""Open-source model files, pinned to exact revisions and fetched once into the Hugging Face cache."""

from functools import lru_cache
from pathlib import Path
from typing import Any

FASHION_CLIP = ("Marqo/marqo-fashionCLIP", "44f4c655124ed71e90cbf528d82f508d69d8a81b")

FILES = {
    "clip_text": (*FASHION_CLIP, "onnx/text_model_quantized.onnx"),
    "clip_vision": (*FASHION_CLIP, "onnx/vision_model_quantized.onnx"),
    "clip_tokenizer": (*FASHION_CLIP, "tokenizer.json"),
}


@lru_cache
def path(name: str) -> Path:
    """Uses the cached copy without touching the network; downloads it only when it is missing."""
    from huggingface_hub import hf_hub_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    repo, revision, file = FILES[name]
    try:
        return Path(hf_hub_download(repo, file, revision=revision, local_files_only=True))
    except LocalEntryNotFoundError:
        return Path(hf_hub_download(repo, file, revision=revision))


@lru_cache
def session(name: str) -> Any:
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 2
    options.log_severity_level = 3
    return onnxruntime.InferenceSession(str(path(name)), options, providers=["CPUExecutionProvider"])


def fetch_all() -> None:
    for name in FILES:
        path(name)
