import os
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

ARTIFACTS = {
    "bge-m3": (
        "aapot/bge-m3-onnx",
        "76a603396f5eb9f03ed51bbab8f4893fcea7b2fe",
        "model.onnx",
    ),
    "nomic-embed-text-v1.5": (
        "nomic-ai/nomic-embed-text-v1.5",
        "e9b6763023c676ca8431644204f50c2b100d9aab",
        "onnx/model_quantized.onnx",
    ),
    "bge-reranker-v2-m3": (
        "onnx-community/bge-reranker-v2-m3-ONNX",
        "6f5ff65298512715a1e669753bc754d2bc8f367b",
        "onnx/model_quantized.onnx",
    ),
}


def model_root() -> Path:
    return Path(os.getenv("MODEL_ROOT", ".cache/models"))


@lru_cache(maxsize=4)
def token_counter(path: Path) -> Callable[[str], int]:
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(path))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    return lambda text: len(tokenizer.encode(text, add_special_tokens=False).ids)


def main() -> None:
    from huggingface_hub import snapshot_download

    for alias, (repository, revision, model_file) in ARTIFACTS.items():
        files = ["tokenizer.json", model_file]
        if alias == "bge-m3":
            files.append(f"{model_file}.data")
        snapshot_download(
            repository, revision=revision, local_dir=model_root() / alias,
            allow_patterns=files, max_workers=2,
        )


if __name__ == "__main__":
    main()
