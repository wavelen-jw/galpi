"""Only this module constructs a provider client. Never inherit a proxy base URL."""

import json
import os
from pathlib import Path
from openai import AsyncOpenAI, OpenAI

MODEL = "gpt-6-luna"
OPTIONS = dict(
    model=MODEL,
    store=False,
    reasoning={"effort": "xhigh", "mode": "standard"},
    service_tier="default",
    include=["reasoning.encrypted_content"],
)
OFFICIAL = "https://api.openai.com/v1"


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
