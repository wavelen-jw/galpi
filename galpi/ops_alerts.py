"""Bounded in-process alarms. Neither request data nor exception text enters mail."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import os
import threading
import time

from .account_mail import address
from .email_login import read

WINDOW = 300
COOLDOWN = 1800
RULES = {
    "save": (1, "저장 문서의 무결성 확인 실패"),
    "server": (5, "서버 요청 오류 집중"),
    "chat": (3, "채팅 응답 실패 반복"),
    "slow": (5, "첫 답변까지 30초 이상 지연 반복"),
    "auth": (20, "인증 실패 또는 요청 제한 집중"),
    "mail": (3, "인증 메일 발송 실패 반복"),
    "logs": (3, "운영 기록 수집 실패 반복"),
}


def classify(event, status, data):
    if event == "error.editor_save_verify":
        return "save"
    if event == "chat.timing":
        if status >= 500:
            return "chat"
        if status == 200 and data.get("firstTextMs", 0) >= 30000:
            return "slow"
    if event == "auth.send-code.delivery":
        return "mail"
    if event.startswith("auth.") and status in (401, 403, 429):
        return "auth"
    if status >= 500 and (event.startswith("auth.") or event.endswith(
            (".GET", ".POST", ".PUT", ".DELETE", ".PATCH"))):
        return "server"
    return None


class Alerts:
    def __init__(self, accounts):
        self.accounts = accounts
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ops-alert")
        self.lock = threading.Lock()
        self.samples = {k: deque(maxlen=n) for k, (n, _) in RULES.items()}
        self.until: dict[str, float] = {}
        self.last = "대기 중"

    def note(self, kind):
        if not kind:
            return
        with self.lock:
            now = time.monotonic()
            if now < self.until.get(kind, 0):
                return
            times = self.samples[kind]
            times.append(now)
            if len(times) < RULES[kind][0] or now - times[0] > WINDOW:
                return
            times.clear()
            self.until[kind] = now + COOLDOWN
            self.last = "발송 대기"
            try:
                self.pool.submit(self.deliver, kind)
            except RuntimeError:
                self.last = "발송 중단"

    def deliver(self, kind):
        count, title = RULES[kind]
        stamp = datetime.now(timezone(timedelta(hours=9))).strftime("%m.%d %H:%M:%S")
        try:
            # Only the sole verified administrator. Never infer a recipient from the sender.
            uid, = os.environ["GALPI_OPS_ADMINS"].split(",")
            with self.accounts.db() as db:
                row = db.execute(
                    "SELECT email FROM galpi_accounts WHERE workspace=? AND first_login IS NOT NULL",
                    (uid,),
                ).fetchone()
                if not row or not read(db, "work.verified." + uid) or read(db, "work.suspended." + uid):
                    raise ValueError()
                recipient = address(row[0])
            mail = self.accounts.mailer
            message = EmailMessage()
            message["From"], message["To"] = mail.sender, recipient
            message["Subject"] = "[모두의 행정AI] 긴급 점검 · " + title
            message.set_content(
                f"{stamp} (한국 시간) 기준 최근 5분 동안 {title} 조건에 해당하는 기록이 "
                f"{count}건 이상 발생했습니다.\n\n관리자 계정으로 로그인한 후 계정 메뉴에서 "
                "운영 현황 → 최근 오류 및 작업번호 조회를 확인하세요.\n"
                "같은 유형의 알림은 30분간 생략합니다."
            )
            mail.send(message, recipient)
            result = "발송 완료"
        except Exception:
            result = "발송 실패 · 수신 계정과 메일 설정 확인"
            with self.lock:
                self.until[kind] = time.monotonic() + 60
        self.last = f"{stamp} · {title} · {result}"
