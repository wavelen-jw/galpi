"""Galpi — model-independent, read-only federated evidence for the independent agent."""

from .runtime import generate
from .skills import Record, Scope, SearchSkill, invalidate
from .live import LiveSource

__version__ = "2.6.15"
__all__ = ["Record", "Scope", "SearchSkill", "LiveSource", "create_app", "generate", "invalidate"]


def create_app(root, provider, *, skills=()):
    from .app import build
    return build(root, provider, skills=skills)
