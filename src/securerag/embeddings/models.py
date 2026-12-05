import os
from threading import Lock
from typing import Any, cast

from securerag.embeddings.assets import ARTIFACTS, model_root
from securerag.embeddings.types import SparseVector


class ModelUnavailable(RuntimeError):
    pass


class _OnnxModel:
    def __init__(self, name: str, pad_token: str, artifact: str) -> None:
        self.name = name
        self.pad_token = pad_token
        self.model_file = ARTIFACTS[artifact][2]
        self._loaded: tuple[Any, Any] | None = None
        self._lock = Lock()

    def run(self, texts: list[str] | list[tuple[str, str]]) -> tuple[Any, dict[str, Any]]:
        import numpy as np
        from onnxruntime import InferenceSession, SessionOptions
        from tokenizers import Tokenizer

        with self._lock:
            if self._loaded is None:
                root = model_root() / self.name
                model = root / self.model_file
                tokenizer_path = root / "tokenizer.json"
                if not model.is_file() or not tokenizer_path.is_file():
                    raise ModelUnavailable(
                        f"{self.name} is missing from the cache. Run make models."
                    )
                has_external_data = self.model_file == "model.onnx"
                if has_external_data and not model.with_suffix(".onnx.data").is_file():
                    raise ModelUnavailable(f"{self.name} external weights are missing")
                tokenizer = Tokenizer.from_file(str(tokenizer_path))
                tokenizer.enable_truncation(max_length=512)
                pad = tokenizer.token_to_id(self.pad_token)
                if pad is None:
                    raise ModelUnavailable(f"{self.name} tokenizer has no padding token")
                tokenizer.enable_padding(pad_id=pad, pad_token=self.pad_token)
                options = SessionOptions()
                options.intra_op_num_threads = int(os.getenv("MODEL_THREADS", "2"))
                session = InferenceSession(
                    str(model), sess_options=options, providers=["CPUExecutionProvider"],
                )
                self._loaded = session, tokenizer
            session, tokenizer = self._loaded
        encoded = tokenizer.encode_batch(texts)
        columns = {
            "input_ids": [item.ids for item in encoded],
            "attention_mask": [item.attention_mask for item in encoded],
            "token_type_ids": [item.type_ids for item in encoded],
        }
        inputs = {
            field.name: np.asarray(columns[field.name], dtype=np.int64)
            for field in session.get_inputs()
        }
        return session.run(None, inputs), columns


def _dense(values: Any, count: int, size: int) -> list[list[float]]:
    import numpy as np

    array = np.asarray(values, dtype=np.float32)
    if array.shape != (count, size) or not np.isfinite(array).all():
        raise ModelUnavailable("Model returned invalid dense vectors")
    norms = np.linalg.norm(array, axis=1, keepdims=True)
    if np.any(norms == 0):
        raise ModelUnavailable("Model returned a zero dense vector")
    return cast(list[list[float]], (array / norms).tolist())


def _sparse(token_ids: list[int], weights: list[float]) -> SparseVector:
    lexical: dict[int, float] = {}
    # XLM-R reserves IDs zero through three for BOS, padding, EOS, and unknown.
    for index, weight in zip(token_ids, weights, strict=True):
        if index > 3 and weight > 0:
            lexical[index] = max(lexical.get(index, 0.0), float(weight))
    indices = sorted(lexical)
    return SparseVector(indices=indices, values=[lexical[index] for index in indices])


class BgeM3Embedder:
    def __init__(self, name: str = "bge-m3") -> None:
        self._model = _OnnxModel(name, "<pad>", "bge-m3")

    def encode(self, texts: list[str]) -> list[tuple[list[float], SparseVector]]:
        import numpy as np

        if not texts:
            return []
        outputs, columns = self._model.run(texts)
        dense = _dense(outputs[0], len(texts), 1024)
        weights = outputs[1]
        if (
            weights.ndim != 3
            or weights.shape != (len(texts), len(columns["input_ids"][0]), 1)
            or not np.isfinite(weights).all()
        ):
            raise ModelUnavailable("BGE-M3 returned invalid lexical weights")
        return [
            (vector, _sparse(ids, lexical))
            for vector, ids, lexical in zip(
                dense, columns["input_ids"], weights[:, :, 0].tolist(), strict=True,
            )
        ]


class NomicEmbedder:
    def __init__(self, name: str = "nomic-embed-text-v1.5") -> None:
        self._model = _OnnxModel(name, "[PAD]", "nomic-embed-text-v1.5")

    def encode(self, texts: list[str], *, query: bool) -> list[list[float]]:
        import numpy as np

        if not texts:
            return []
        prefix = "search_query: " if query else "search_document: "
        outputs, columns = self._model.run([prefix + text for text in texts])
        values = outputs[0]
        if values.ndim == 3:
            mask = np.asarray(columns["attention_mask"], dtype=np.float32)[..., None]
            values = (values * mask).sum(axis=1) / mask.sum(axis=1).clip(min=1)
        return _dense(values - values.mean(axis=1, keepdims=True), len(texts), 768)


class Reranker:
    def __init__(self, name: str = "bge-reranker-v2-m3") -> None:
        self._model = _OnnxModel(name, "<pad>", "bge-reranker-v2-m3")

    def score(self, query: str, passages: list[str]) -> list[float]:
        import numpy as np

        if not passages:
            return []
        outputs, _ = self._model.run([(query, passage) for passage in passages])
        logits = np.asarray(outputs[0]).reshape(-1)
        if logits.size != len(passages) or not np.isfinite(logits).all():
            raise ModelUnavailable("Reranker returned invalid scores")
        return cast(list[float], logits.astype(float).tolist())
