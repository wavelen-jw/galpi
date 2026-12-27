"""Turn-local disclosure of the selected model's existing tools. Never grant a new capability."""
from .backend.runtime import limits, schema

_GROUP = {"web_search": "web", "search_web": "web",
          "personal_memory": "memory", "read": "sources", "search": "sources",
          "search_in": "sources", "related": "sources"}
_HELP = {"web": "web은 웹 검색·최신 정보·공개 출처 확인",
         "sources": "sources는 알고 있는 참조의 원문 열람·연관 기록 확인",
         "memory": "memory는 장기 기억 저장·변경·삭제"}


def _name(tool):
    return tool.get("name", tool["type"])


def _request(groups):
    return schema("request_tools", "추가 도구가 필요할 때만 요청한다. " +
                  ", ".join(_HELP[key] for key in groups) + ". 요청 자체로 실행되지는 않는다.",
                  {"group": {"type": "string", "enum": groups}})


MENU_RESERVE = limits(_request(list(_HELP))) + 1


class ToolMenu:
    def __init__(self, *, custom_sources=False, compact=False):
        self.compact = compact and not custom_sources
        self.custom_sources = custom_sources
        self.opened = set()
        self.pending = ()
        self.offered = set()
        self.enabled_this_round = False

    def select(self, allowed, *, unread, last):
        self.enabled_this_round = False
        visible, hidden = [], set()
        for tool in allowed:
            key = _name(tool)
            group = _GROUP.get(key)
            if key == "search" and group not in self.opened and not self.custom_sources:
                # Use the existing, permission-scoped query executor immediately.
                visible.append(dict(tool, description="제공된 근거가 부족할 때만 파일·과거 대화·저장 자료에서 검색한다."))
                continue
            if key == "search" or (key == "search_in" and not self.compact):
                # Preserve the collection boundary, especially for live connectors.
                visible.append(tool)
                continue
            if not group or group in self.opened or (unread and key == "read"):
                visible.append(tool)
            else:
                hidden.add(group)
        self.pending = [] if last else [k for k in _HELP if k in hidden]
        if self.pending:
            visible.append(_request(self.pending))
        self.offered = {_name(t) for t in visible}
        return visible

    def enable(self, args):
        if (type(args) is not dict or set(args) != {"group"} or args["group"] not in self.pending):
            raise PermissionError
        group = args["group"]
        self.opened.add(group)
        self.enabled_this_round = True
        return {"enabled": group, "executed": False}
