"""Turn-local disclosure of Luna's existing tools. Never grant a new capability."""
from .backend.runtime import limits, schema

_GROUP = {"web_search": "web", "search_web": "web",
          "personal_memory": "memory", "read": "sources", "search": "sources",
          "search_in": "sources", "related": "sources"}
_HELP = {"web": "web은 웹 검색·최신 정보·공개 출처 확인",
         "sources": "sources는 더 필요한 파일·과거 대화·저장 자료 조회",
         "memory": "memory는 장기 기억 저장·변경·삭제"}


def _name(tool):
    return tool.get("name", tool["type"])


def _request(groups):
    return schema("request_tools", "추가 도구가 필요할 때만 요청한다. " +
                  ", ".join(_HELP[key] for key in groups) + ". 요청 자체로 실행되지는 않는다.",
                  {"group": {"type": "string", "enum": groups}})


MENU_RESERVE = limits(_request(list(_HELP))) + 1


class ToolMenu:
    def __init__(self):
        self.opened = set()
        self.pending = ()
        self.offered = set()

    def select(self, allowed, *, unread, last):
        visible, hidden = [], set()
        for tool in allowed:
            key = _name(tool)
            group = _GROUP.get(key)
            if last or not group or group in self.opened or (unread and key == "read"):
                visible.append(tool)
            else:
                hidden.add(group)
        self.pending = [k for k in _HELP if k in hidden]
        if self.pending:
            visible.append(_request(self.pending))
        self.offered = {_name(t) for t in visible}
        return visible

    def enable(self, args):
        if (type(args) is not dict or set(args) != {"group"} or args["group"] not in self.pending):
            raise PermissionError
        group = args["group"]
        self.opened.add(group)
        return {"enabled": group, "executed": False}
