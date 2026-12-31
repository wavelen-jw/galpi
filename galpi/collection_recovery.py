"""One bounded, durable recovery schedule per report revision.

The existing problem column holds only public diagnostics, never provider output,
raw exceptions or submitted text. Before this format it held a single message.
The lease expiry doubles as a not-before time while a retry has no worker.
A new revision clears problem, so an older delay cannot hold up a new receipt.
"""
import json

import httpx
from openai import APIConnectionError

from .backend.store import dump, now

DELAYS = (5, 20)
REASONS = {
    "source": "반영본 원문을 읽을 수 없습니다.",
    "ai": "AI 연결 또는 자료 전송 권한을 확인할 수 없습니다.",
    "empty": "AI 응답에서 원고를 받지 못했습니다.",
    "refused": "AI가 보고서 작성 요청을 거절했습니다.",
    "connection": "AI 응답이 늦거나 연결이 끊겼습니다.",
    "output": "AI가 원고를 끝까지 작성하지 못했습니다.",
    "overflow": "원고를 줄여도 한 쪽을 넘습니다.",
    "timeout": "온편집에서 조판 응답을 받지 못했습니다.",
    "sandbox": "서버에서 조판 브라우저의 격리 환경을 시작할 수 없습니다.",
    "runtime": "온편집 조판 환경을 사용할 수 없습니다.",
    "integrity": "저장한 HWPX와 원고가 일치하는지 확인하지 못했습니다.",
    "layout": "온편집에서 한 쪽과 내용 넘침 여부를 확인하지 못했습니다.",
}
ACTIONS = {
    "source": "기관별 제출본을 확인한 뒤 다시 작성하세요.",
    "ai": "보고 지침에서 모델과 전송 범위를 확인하세요.",
    "refused": "보고 지침과 전송 자료를 확인하거나 자동 집계를 선택하세요.",
    "connection": "연결 상태를 확인한 뒤 다시 작성하세요.",
    "output": "필수 항목을 중심으로 보고 지침을 줄이거나 자동 집계를 선택하세요.",
    "number": "기관별 집계 원본에서 단위와 합계를 확인하고 비율은 분자와 기준 합계를 지정해 주세요.",
    "overflow": "직접 수정한 문장이나 보고 지침을 조정하세요.",
    "timeout": "잠시 후 다시 작성하세요.",
    "sandbox": "관리자에게 보고서 조판 서버의 격리 설정 확인을 요청하세요.",
    "runtime": "온편집 연결을 확인한 뒤 다시 작성하세요.",
    "layout": "온편집 연결을 확인한 뒤 다시 작성하세요.",
    "integrity": "다시 작성한 뒤에도 문제가 계속되면 관리자에게 문의하세요.",
}


def events(problem):
    if not problem or not problem.startswith("["):
        return []
    try:
        return json.loads(problem)
    except ValueError:
        return []


def describe(run, prior):
    failures = events(run["problem"])
    if not failures:
        return run["problem"] or "", None
    error, scheduled, completed = "", None, None
    if run["state"] == "failed":
        state = "stopped"
        last = failures[-1]
        action = ACTIONS.get(last["category"], "다시 작성하거나 보고 지침에서 자동 집계를 선택하세요.")
        error = last["reason"] + " " + action
        if last["category"] in ("output", "format", "empty"):
            first = next((e for e in failures if e["category"] == "number"), None)
            if first:
                error += " 앞선 수치 검증에서 " + first["reason"] + " " + ACTIONS["number"]
    elif run["state"] == "pending":
        state = "running" if run["lease"] else "scheduled"
        if not run["lease"]:
            scheduled = run["expires"]
    else:
        state = "recovered"
        completed = prior["created"] if prior else None
    return error, dict(state=state, events=failures, nextAt=scheduled, completedAt=completed)


def failure(stage, exc=None):
    from .collection_insight import EmptyResponse, InvalidManuscript, OutputLimit, RefusedResponse, Unavailable

    if isinstance(exc, InvalidManuscript):
        return dict(time=now(), category=exc.category, code=exc.code, reason=exc.reason), True
    if isinstance(exc, OutputLimit):
        # The worker starts afresh with current permissions and documents.
        # No partial answer is stored, continued or fed back to the model.
        return dict(time=now(), category="output", code="output", reason=REASONS["output"]), exc.partial
    elif isinstance(exc, EmptyResponse):
        stage = "empty"
    elif isinstance(exc, RefusedResponse):
        stage = "refused"
    elif isinstance(exc, Unavailable):
        # This includes revoked access, a changed provider and a suspended account.
        stage = "ai"
    elif stage == "ai" and (
        isinstance(exc, (TimeoutError, ConnectionError, APIConnectionError, httpx.TransportError))
        or getattr(exc, "status_code", None) in (408, 429, 500, 502, 503, 504)
        or isinstance(exc, RuntimeError) and exc.args == ("provider_failure",)
        or isinstance(exc, ValueError) and exc.args == ("local_provider_error",)
    ):
        stage = "connection"
    if stage not in REASONS:
        stage = "layout"
    return dict(time=now(), category=stage, code=stage, reason=REASONS[stage]), stage in ("layout", "timeout", "connection", "empty")


def record(db, task, event, transient):
    history = events(task["problem"])
    attempt = len(history)
    due = event["time"] + DELAYS[attempt] if transient and attempt < len(DELAYS) else None
    db.execute(
        """UPDATE collection_report_runs SET state=?,problem=?,lease=NULL,expires=?
           WHERE job=? AND version=? AND lease=? AND state='pending'""",
        ("pending" if due else "failed", dump([*history, event]), due, task["job"], task["version"], task["lease"]),
    )
