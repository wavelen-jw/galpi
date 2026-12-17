"""Only this module constructs a provider client. Never inherit a proxy base URL."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Literal, TypedDict, overload
import os
from pathlib import Path
from openai import AsyncOpenAI, OpenAI

if TYPE_CHECKING:
    from openai.types.shared_params.reasoning import Reasoning
    from openai.types.responses.response_includable import ResponseIncludable

MODEL = "gpt-6-luna"


class RequestOptions(TypedDict):
    model: str
    store: bool
    reasoning: Reasoning
    service_tier: Literal["default"]
    include: list[ResponseIncludable]


OPTIONS: RequestOptions = {
    "model": MODEL,
    "store": False,
    "reasoning": {"effort": "xhigh", "mode": "standard"},
    "service_tier": "default",
    "include": ["reasoning.encrypted_content"],
}
OFFICIAL = "https://api.openai.com/v1"


@overload
def client(asynchronous: Literal[True]) -> AsyncOpenAI: ...


@overload
def client(asynchronous: Literal[False] = False) -> OpenAI: ...


def client(asynchronous=False):
    key = os.environ.get("OPENAI_API_KEY")
    if not key and os.environ.get("CHATNEXT_APPROVED_KEY_FILE"):
        key = json.loads(Path(os.environ["CHATNEXT_APPROVED_KEY_FILE"]).read_text())[
            "apiKey"
        ]
    if not key:
        raise RuntimeError("credential_unavailable")
    cls = AsyncOpenAI if asynchronous else OpenAI
    return cls(api_key=key, base_url=OFFICIAL, timeout=100, max_retries=0)


def original(item):
    return item.model_dump(mode="json", exclude_unset=True)
