"""Pinned embedding providers. No Hub lookup or remote code discovery."""

import hashlib
import json
import os
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Protocol

import numpy as np

E5 = "Xenova/multilingual-e5-small"
E5_REV = "761b726dd34fb83930e26aab4e9ac3899aa1fa78"
E5_FILES = {
    "model.onnx": "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193",
    "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
}
_lock = threading.RLock()


class BatchEncoder(Protocol):
    def encode(self, texts: list[str], role: str) -> np.ndarray: ...


# The Galpi web app and index workers bind Nemotron here. Only the standalone
# backend uses the local E5 default outside that scope.
local_backend: ContextVar[tuple["Contract", Callable[[], tuple | BatchEncoder]] | None] = ContextVar("chatnext_local_embedding_backend", default=None)


class EmbeddingError(RuntimeError):
    pass


@contextmanager
def query_slot():
    """Serialize a query's cache recheck and encode with preload and indexing."""
    with _lock:
        yield


@dataclass(frozen=True)
class Contract:
    model: str
    revision: str
    dim: int
    length: int
    dtype: str
    prompt: str
    pooling: str = "attention-mask-mean/prefix-mrl/l2"
    storage: str = "little-endian-float32"
    representation: str = "document:filename+plain,plain;record:title+body;v1"

    @property
    def key(self):
        raw = json.dumps(asdict(self), sort_keys=True).encode()
        return hashlib.sha256(raw).hexdigest()


def contract():
    if backend := local_backend.get():
        return backend[0]
    name = os.getenv("CHATNEXT_EMBEDDING", "e5")
    if name == "e5":
        return Contract(E5, E5_REV, 384, 256, "onnx-int8", "e5-prefix;3500-char")
    if name == "lexical":
        return Contract("lexical", "none", 0, 0, "none", "none")
    raise EmbeddingError("unknown_embedding_provider")


def batch_size():
    try:
        size = int(os.getenv("CHATNEXT_EMBED_BATCH", "8"))
    except ValueError as exc:
        raise EmbeddingError("invalid_embedding_batch") from exc
    if not 1 <= size <= 512:
        raise EmbeddingError("invalid_embedding_batch")
    return size


def verify(folder, files):
    for name, expected in files.items():
        with (folder / name).open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
                raise EmbeddingError("embedding_asset_checksum:" + name)


@lru_cache(maxsize=1)
def _load_e5(folder):
    root = Path(folder)
    if not (root / "model.onnx").is_file():
        return None
    verify(root, E5_FILES)
    import onnxruntime as ort
    from tokenizers import Tokenizer

    ort.disable_telemetry_events()
    tok = Tokenizer.from_file(str(root / "tokenizer.json"))
    tok.enable_truncation(max_length=256)
    tok.enable_padding(pad_id=1, pad_token="<pad>")
    cfg = ort.SessionOptions()
    cfg.intra_op_num_threads = 2
    return tok, ort.InferenceSession(
        str(root / "model.onnx"), cfg, providers=["CPUExecutionProvider"]
    )


def encoder():
    c = contract()
    if c.model == "lexical":
        return None
    try:
        with _lock:
            if backend := local_backend.get():
                return backend[1]()
            return _load_e5(os.getenv("CHATNEXT_E5_DIR", ".models/e5"))
    except EmbeddingError:
        raise
    except Exception as exc:
        raise EmbeddingError("embedding_load_failed:" + type(exc).__name__) from exc


encoder.cache_clear = _load_e5.cache_clear


def encode(texts, role) -> list[np.ndarray] | list[None]:
    c = contract()
    backend = encoder()
    if not backend:
        return [None] * len(texts)
    if role not in {"query", "passage"}:
        raise ValueError("invalid_embedding_role")
    rows: list[np.ndarray] = []
    try:
        with _lock:
            for i in range(0, len(texts), batch_size()):
                group = texts[i : i + batch_size()]
                if not isinstance(backend, tuple):
                    result = backend.encode(group, role)
                elif c.model == E5:
                    tok, net = backend
                    records = tok.encode_batch([role + ": " + t for t in group])
                    ids = np.array([e.ids for e in records], dtype=np.int64)
                    mask = np.array([e.attention_mask for e in records], dtype=np.int64)
                    feed = dict(
                        input_ids=ids,
                        attention_mask=mask,
                        token_type_ids=np.zeros_like(ids),
                    )
                    hidden = net.run(
                        None, {k.name: feed[k.name] for k in net.get_inputs()}
                    )[0]
                    v = (np.asarray(hidden) * mask[:, :, None]).sum(1) / mask.sum(1)[:, None]
                    result = v / np.maximum(
                        np.linalg.norm(v, axis=1, keepdims=True), 1e-12
                    )
                else:
                    import torch

                    tok, net = backend
                    if not callable(tok) or not callable(net) or not hasattr(net, "device"):
                        raise EmbeddingError("invalid_torch_backend")
                    with torch.inference_mode():
                        if c.prompt == "query: /passage: ":
                            group = [role + ": " + text for text in group]
                        inputs = tok(
                            group,
                            padding=True,
                            truncation=True,
                            max_length=c.length,
                            return_tensors="pt",
                        )
                        move = getattr(inputs, "to", None)
                        if not callable(move):
                            raise EmbeddingError("invalid_tokenizer_output")
                        inputs = move(net.device)
                        if not isinstance(inputs, Mapping):
                            raise EmbeddingError("invalid_tokenizer_output")
                        attention = inputs.get("attention_mask")
                        if attention is None:
                            raise EmbeddingError("missing_attention_mask")
                        output = net(**inputs, use_cache=False)
                        hidden = getattr(output, "last_hidden_state", None)
                        if hidden is None:
                            raise EmbeddingError("invalid_embedding_output")
                        mask = attention.unsqueeze(-1).float()
                        pooled = (hidden * mask).sum(1) / mask.sum(1)
                        result = (
                            torch.nn.functional.normalize(pooled[:, : c.dim], dim=-1)
                            .cpu()
                            .numpy()
                        )
                if result.shape != (len(group), c.dim):
                    raise EmbeddingError("embedding_dimension_mismatch")
                if not np.isfinite(result).all():
                    raise EmbeddingError("nonfinite_embedding")
                rows.extend(result.astype("<f4"))
    except EmbeddingError:
        raise
    except Exception as exc:
        raise EmbeddingError(
            "embedding_inference_failed:" + type(exc).__name__
        ) from exc
    return rows
