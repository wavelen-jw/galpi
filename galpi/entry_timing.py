"""Coarse, anonymous timings. Never admit a user or authenticate an editor here."""

from collections import OrderedDict
import re
import secrets
import threading
import time


PHASES = ("invitationMs", "admissionMs", "frameMs", "ticketMs", "bridgeMs", "syncMs", "displayMs")
STAGES = ("참여 준비", "방·권한 확인", "편집기 준비", "문서 열기", "편집기 연결", "동기화", "화면 표시")
ROLES = {1: "개설자", 2: "참여 회원", 3: "게스트"}
ENGINES = ("미확인", "브라우저 요청", "저장소 재사용", "준비 실패")
ENGINE_TIMES = ("coreStartMs", "verifiedMs", "compileMs", "frameElapsedMs")
FIELDS = {*PHASES, *ENGINE_TIMES, "entryRole", "engine", "longest", "retry"}
EVENT = "browser.live.startup"
SLOW_MS = 6000


def parse(data, guest=False):
    """Classify the longest observed phase. Frame loading and admission overlap."""

    def integer(key, maximum, default=None):
        n = data.get(key, default)
        if type(n) is not int or not 0 <= n <= maximum:
            raise ValueError()
        return n

    duration = integer("durationMs", 86_400_000)
    status = (200, 422, 408)[integer("outcome", 2)]
    role = 3 if guest else integer("entryRole", 2)
    if not role:
        raise ValueError()
    values = dict(entryRole=role, engine=integer("engine", 3, 0), retry=integer("retry", 1, 0))
    for key in PHASES:
        if key in data:
            values[key] = integer(key, duration)
    # Diagnostics from an engine started before the click can exceed duration.
    for key in ENGINE_TIMES:
        if key in data:
            values[key] = integer(key, 86_400_000)
    if status != 200 or duration >= SLOW_MS:
        longest = max(PHASES, key=lambda k: values.get(k, 0))
        if values.get(longest):
            values["longest"] = PHASES.index(longest) + 1
    return status, duration, values


class GuestReports:
    """A successful guest admission allows one timing sample for two minutes.

    Keep only the independent random receipt and the HTTP timing trace. A
    worker change may lose a sample. It cannot grant access to anything.
    """

    def __init__(self, capacity=4096):
        self.pending = OrderedDict()
        self.capacity = capacity
        self.lock = threading.Lock()

    def issue(self, trace):
        receipt = secrets.token_hex(24)
        with self.lock:
            now = time.monotonic()
            while self.pending and (
                len(self.pending) >= self.capacity or next(iter(self.pending.values()))[0] <= now
            ):
                self.pending.popitem(last=False)
            self.pending[receipt] = (now + 120, trace)
        return receipt

    def take(self, receipt):
        if not re.fullmatch("[0-9a-f]{48}", receipt):
            return None
        with self.lock:
            expiry, trace = self.pending.pop(receipt, (0, None))
        return trace if time.monotonic() < expiry else None
