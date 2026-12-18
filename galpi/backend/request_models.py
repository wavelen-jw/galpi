"""Request validation shared by Chat Next and the authenticated Galpi API."""
from typing import Literal

from pydantic import BaseModel, Field


class Send(BaseModel):
    text: str = Field(min_length=1, max_length=200000)
    parent: str | None = None
    files: list[str] = Field(default_factory=list)
    approve: bool = False
    history: bool = False
    web: bool = False
    correction: bool = False
    workspace: str | None = Field(default=None, max_length=200)
    target: str | None = Field(default=None, max_length=40)
    onedit: dict | None = None


class DirectSend(Send):
    # The authenticated Galpi composer submits the actual selected attachments.
    # Keep the old API contract for other clients and for the public preview.
    text: str = Field(min_length=1)
    use_attached: bool = Field(default=False, strict=True)
    # The authenticated site's registry validates the id before any side effects.
    model: str | None = Field(default=None, strict=True)
    auto_tools: bool = Field(default=False, strict=True)
    # Opt in per message. Legacy callers and the unauthenticated preview have no menu.
    writing_mode: Literal["auto", "off"] | None = None
    # Reuse a visible request in the same chat without creating a new chat.
    retry_of: str | None = Field(default=None, max_length=40)


class Fork(BaseModel):
    before: str
    explicit: bool = Field(default=False, strict=True)


class Toggle(BaseModel):
    enabled: bool


class ArchiveCode(BaseModel):
    code: str = Field(min_length=1, max_length=128)


class Memory(BaseModel):
    body: str = Field(min_length=1, max_length=4000)
    scope: str = Field(max_length=200)
    kind: Literal["preference", "fact", "method", "experience", "role", "background",
                  "progress", "work_method"] = "preference"
    confirmed: bool
    active: bool = True
