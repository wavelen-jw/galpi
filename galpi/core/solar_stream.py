"""Prevent Solar's text-formatted tool protocol from reaching the answer channel."""
import re


CALL_END = "<|tool_call:end|>"
ARG_END = "<|tool_arg:end|>"
END_FOR = {
    "<|tool_call:start|>": CALL_END,
    "<|tool_arg:start|>": ARG_END,
    "<|tool_arg:value|>": ARG_END,
    CALL_END: "",
    ARG_END: "",
}
MARKER = re.compile("|".join(map(re.escape, END_FOR)))
PREFIXES = frozenset(marker[:i] for marker in END_FOR for i in range(1, len(marker)))
LONGEST_PREFIX = max(map(len, PREFIXES))


class ToolTextFilter:
    def __init__(self):
        self.tail = ""
        self.closer = ""
        self.removed = 0
        self.unclosed = False

    def feed(self, content):
        content = self.tail + content
        self.tail = ""
        pieces = []
        while content:
            if self.closer:
                end = content.find(self.closer)
                if end < 0:
                    self.tail = content[-(len(self.closer) - 1):]
                    break
                content = content[end + len(self.closer):]
                self.closer = ""
                continue
            marker = MARKER.search(content)
            if marker:
                pieces.append(content[:marker.start()])
                self.removed += 1
                self.closer = END_FOR[marker.group()]
                content = content[marker.end():]
                continue
            limit = min(len(content), LONGEST_PREFIX)
            keep = next((n for n in range(limit, 0, -1) if content[-n:] in PREFIXES), 0)
            if keep:
                self.tail = content[-keep:]
                pieces.append(content[:-keep])
            else:
                pieces.append(content)
            break
        return "".join(pieces)

    def finish(self):
        payload = self.tail
        self.tail = ""
        tool_prefix = len(payload) > 2 and "<|tool_".startswith(payload)
        if self.closer or tool_prefix or payload.startswith("<|tool_"):
            self.unclosed = True
            if not self.closer:
                self.removed += 1
            return ""
        return payload


def clean_tool_text(text):
    filter_ = ToolTextFilter()
    body = filter_.feed(text) + filter_.finish()
    return body, filter_.removed
