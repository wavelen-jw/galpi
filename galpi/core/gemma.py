"""Tool-free second pass, never a selectable author or a history destination."""
import os
from pathlib import Path

from galpi.backend.compaction import Capabilities
from galpi.backend.edit_guidance import COMMON_INSTRUCTIONS
from .inkling import OpenRouterTransport, Profile
from .solar import ProviderProblem


class GemmaEditor(OpenRouterTransport):
    profile = Profile(model="google/gemma-4-31b-it", version="google/gemma-4-31b-it-20260402",
                      route="primeintellect/fp8", window=262144, prices=(0.12, 0.34))
    capabilities = Capabilities(profile.window, 16_384, summary=False)
    effort = "enabled"
    native_media = False
    requires_tools = False
    compaction_mode = "full"
    instructions = COMMON_INSTRUCTIONS
    instruction_suffix = ""
    stream = summarize = None  # Cannot be registered as a primary model.

    def params(self, *, formatting=False):
        if not formatting:
            raise ValueError("editor_only")
        return super().params(formatting=True) | {"reasoning": {"enabled": True}}

    def format_stream(self, inputs, cap):
        if ([v.get("role") for v in inputs] != ["user", "assistant", "user"]
                or any(set(v) != {"role", "content"} for v in inputs)
                or not isinstance(inputs[0]["content"], list) or len(inputs[0]["content"]) != 1
                or inputs[0]["content"][0].get("type") != "input_text"
                or not all(isinstance(v["content"], str) for v in inputs[1:])):
            raise ProviderProblem("invalid_editor_input")
        return super().format_stream(inputs, cap)


def configured():
    """An absent editor must not disable chat or redirect the draft to its author."""
    path = os.getenv("GALPI_GEMMA_KEY_FILE")
    try:
        key = Path(path).read_text().strip() if path else os.getenv("OPENROUTER_API_KEY")
        return GemmaEditor(key)
    except (OSError, ValueError):
        return None
