"""Pinned BF16 encoder for the independent agent only."""
import json
import logging
import os
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from galpi.backend import embeddings

MODEL = "nvidia/Nemotron-3-Embed-1B-BF16"
REVISION = "0cdc5d16d358570653f9cbc2cff1f15cdf47cbdb"
CONTRACT = embeddings.Contract(
    MODEL, REVISION, 2048, 512, "bfloat16", "query: /passage: ",
    pooling="bidirectional/left-pad/masked-mean-fp32/l2",
)


@lru_cache(maxsize=1)
def load():
    # Merely configuring an endpoint must never route local data off-host.
    device = os.getenv("CHATNEXT_EMBED_DEVICE", "auto")
    if device == "api":
        from .embedding_api import EmbeddingAPI
        return EmbeddingAPI(CONTRACT)

    import torch
    from transformers import AutoModel, AutoTokenizer

    root = Path(os.getenv("ASTRA_NEMOTRON_DIR", ".models/nemotron-3-embed-1b-bf16"))
    manifest = json.loads(Path(__file__).with_suffix(".json").read_text())
    embeddings.verify(root, manifest)
    tok = AutoTokenizer.from_pretrained(root, local_files_only=True, trust_remote_code=False,
                                        padding_side="left")
    if tok.pad_token_id is None:
        tok.pad_token = tok.eos_token
    if device == "auto":
        device = "cuda" if torch.cuda.is_available() else "cpu"
    if device not in {"cpu", "cuda"}:
        raise embeddings.EmbeddingError("embedding_device_unavailable")
    model = AutoModel.from_pretrained(
        root, local_files_only=True, trust_remote_code=False, use_safetensors=True,
        dtype=torch.bfloat16, attn_implementation="eager",
    ).to(device).eval()
    if (model.config.is_causal is not False or model.config.hidden_size != CONTRACT.dim
            or model.dtype != torch.bfloat16):
        raise embeddings.EmbeddingError("invalid_nemotron_contract")
    return tok, model


@contextmanager
def selected():
    """Scope the private agent without changing model selection for other apps."""
    if os.getenv("CHATNEXT_EMBEDDING") == "lexical":
        yield
        return
    token = embeddings.local_backend.set((CONTRACT, load))
    try:
        yield
    finally:
        embeddings.local_backend.reset(token)


def prepare_queries():
    """Prime the existing process-local model under the shared inference lock."""
    if os.getenv("CHATNEXT_EMBEDDING") == "lexical":
        return
    start = time.monotonic()
    try:
        with selected():
            embeddings.encode([""], "query")
    except embeddings.EmbeddingError:
        # Existing on-demand search handles retry and lexical fallback.
        logging.getLogger(__name__).warning("galpi.query_encoder.unavailable")
        return
    logging.getLogger(__name__).info("galpi.query_encoder.ready ms=%d", (time.monotonic() - start) * 1000)


class EmbeddingScope:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        with selected():
            await self.app(scope, receive, send)
