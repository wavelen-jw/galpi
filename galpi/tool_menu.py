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


SEARCH = "제공된 근거가 부족할 때만 파일·과거 대화·저장 자료에서 검색한다."
REQUEST = "추가 도구가 필요할 때만 요청한다."


def _request(groups, config=None):
    config = config or {}
    return schema("request_tools", config.get("request", REQUEST) + " " +
                  ", ".join(config.get("tool_" + key, _HELP[key]) for key in groups) + ". 요청 자체로 실행되지는 않는다.",
                  {"group": {"type": "string", "enum": groups}})


def menu_reserve(config):
    return limits(_request(list(_HELP), config)) + 1 + max(0, limits(config.get("search", SEARCH)) - limits(SEARCH))


class ToolMenu:
    def __init__(self, *, custom_sources=False, compact=False, config=None):
        self.config = config or {}
        self.compact = compact and not custom_sources
        self.custom_sources = custom_sources
        self.opened = set()
        self.pending = ()
        self.offered = set()
        self.enabled_this_round = False

    def select(self, allowed, *, unread, last, complete_branch=False):
        self.enabled_this_round = False
        visible, hidden = [], set()
        for tool in allowed:
            key = _name(tool)
            group = _GROUP.get(key)
            if key == "search" and group not in self.opened and not self.custom_sources:
                # Use the existing, permission-scoped query executor immediately.
                visible.append(dict(tool, description=self.config.get("search", SEARCH)))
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
            config = self.config
            if complete_branch and config.get("tool_sources", _HELP["sources"]) == _HELP["sources"]:
                # Keep metadata reachable. The short description fits the existing menu reserve.
                config = dict(config, tool_sources="sources는 이 대화만 조회 가능(본문 제공됨)")
            visible.append(_request(self.pending, config))
        self.offered = {_name(t) for t in visible}
        return visible

    def enable(self, args):
        if (type(args) is not dict or set(args) != {"group"} or args["group"] not in self.pending):
            raise PermissionError
        group = args["group"]
        self.opened.add(group)
        self.enabled_this_round = True
        return {"status": "ready", "group": group,
                "next": "장기 기억 변경은 personal_memory로 실행합니다." if group == "memory"
                        else "추가된 도구로 요청한 작업을 실행합니다."}
