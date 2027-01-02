"""Host-owned operations. Never resolve an uploaded package, URL or client-supplied handler."""

from collections.abc import Callable
from typing import NotRequired, TypedDict


class HostOperation(TypedDict):
    version: Callable[[str, str], str | None]
    operation: str
    name: str
    field: str
    extra_fields: NotRequired[list[str]]
    short: str
    tags: list[str]
    description: str
    example: str
    permissions: list[str]
    conditions: list[str]


def _compilation_version(key, operation):
    # The verified guide fingerprint also binds the optional cover to old receipts.
    from .writing import catalog

    return next((m["sha256"] for m in catalog(operations_only=True)
                 if m["key"] == key and m.get("operation") == operation), None)


# Only host code can add an operation and its version provider. IDs are
# outside the 32-hex package namespace. Local apps need no writing guide.
OPERATIONS: dict[str, HostOperation] = {
    "weekly-compilation": HostOperation(
        version=_compilation_version,
        operation="compile-hwpx", name="파일 합치기", field="업무 자동화", extra_fields=["보고서·문서작성"],
        short="한글 문서(HWPX)를 순서대로 합칩니다", tags=["한글 문서", "HWPX", "병합"],
        description="HWPX 파일을 원하는 순서로 합쳐 내려받거나 업무공간에 저장합니다. 첫 쪽 요약은 선택 사항입니다.",
        example="계획서와 참고 자료를 한 문서로 합칩니다.",
        permissions=["직접 선택한 HWPX 파일 읽기", "합친 문서 저장"],
        conditions=["원본 합치기는 AI를 사용하지 않습니다.",
                    "첫 쪽 요약을 선택하고 대화에서 전송할 때만 선택한 모델이 자료를 읽습니다."],
    ),
}
FORMER_SKILLS = ("weekly-compilation",)


def reference(kind, key):
    """Read old pins and immutable bundle editions without rewriting their contents."""
    return ("plugin" if kind == "skill" and key in FORMER_SKILLS else kind, key)


def removed_setting(uid, key):
    return "galpi.plugin.removed." + key + "." + uid


def registered(db, uid):
    """Registration controls discovery. The document action still checks its own ACL."""
    from .tool_market_store import PUBLISHER_NAME

    settings = {removed_setting(uid, key): key for key in OPERATIONS}
    removed = {settings[r[0]] for r in db.execute(
        "SELECT name FROM settings WHERE name=ANY(?::text[])", (list(settings),))}
    for key, app in OPERATIONS.items():
        version = app["version"](key, app["operation"])
        if version:
            yield dict(app, id=key, version=version, installed=key not in removed, author=PUBLISHER_NAME)
