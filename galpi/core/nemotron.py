"""Pinned local BF16 encoder for the independent agent only."""
import json
import os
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
    import torch
    from transformers import AutoModel, AutoTokenizer

    root = Path(os.getenv("ASTRA_NEMOTRON_DIR", ".models/nemotron-3-embed-1b-bf16"))
    manifest = json.loads(Path(__file__).with_suffix(".json").read_text())
    embeddings.verify(root, manifest)
    tok = AutoTokenizer.from_pretrained(root, local_files_only=True, trust_remote_code=False,
                                        padding_side="left")
    if tok.pad_token_id is None:
        tok.pad_token = tok.eos_token
    device = os.getenv("CHATNEXT_EMBED_DEVICE", "auto")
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


class EmbeddingScope:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        with selected():
            await self.app(scope, receive, send)
