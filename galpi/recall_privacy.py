"""Conversation-use restrictions, independent of saved preference lookup."""
import re

from .backend.request_models import _THIS_CHAT

# A prohibition on accessing other conversations doesn't forbid checking
# saved preferences. Match the request itself, never retrieved text.
_NO_CHAT_SEARCH = re.compile(
    r"(?:(?:이전|예전|다른|지난|과거)\s*(?:대화|채팅|세션)|(?:대화|채팅)\s*(?:기록|이력))"
    r"(?:방|의|에서|은|는|을|를|도|\s)*(?:(?:기록|이력|내용)(?:은|는|을|를|도)?\s*)?"
    r"(?:(?:검색|조회|참고|참조|사용|활용)하거나\s*)?"
    r"(?:검색|조회|참고|참조|사용|활용)(?:은|을|는|를)?\s*하지\s*(?:말|마)"
    r"|\b(?:do not|don't) (?:search|use|read) (?:my )?(?:past|other|previous) (?:chats|conversations)\b", re.I)
_PRIVATE = re.compile(
    r"(?:이번|현재|이)\s*(?:대화|채팅)(?:방)?\s*안(?:에서|에|로)?만"
    r"|(?:다른|다음)\s*(?:대화|채팅)(?:방)?(?:에|에는|에서)?\s*(?:저장|전달|적용|사용)하지\s*(?:말|마)")


def no_past(text):
    return bool(_NO_CHAT_SEARCH.search(text))


def chat_local(text):
    return bool(_THIS_CHAT.search(text) or _PRIVATE.search(text))
