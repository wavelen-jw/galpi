"""Conservative checks on new data only. Never return matched values."""
import re

from starlette.exceptions import HTTPException

CONTACT = re.compile(
    r"(?<!\d)(?:01[016789][- ]?\d{3,4}[- ]?\d{4}|\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])[- ]?[1-8]\d{6})(?!\d)"
    r"|[\w.+-]{1,64}@[\w.-]{1,120}\.[A-Za-z]{2,}"
    r"|(?:계좌(?:번호)?|카드번호|account[_ -]?number)[\"' :：=]{0,12}\d[\d -]{7,24}"
    r"|(?:api[_-]?key|access[_-]?token|password|비밀번호|secret)[\"']?\s*[:=]\s*[\"']?[^\s\"']{4,}"
    r"|bearer\s+[a-z0-9_.-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY", re.I)
KEY = re.compile(r"^(?:계좌번호|주민등록번호|카드번호|휴대전화|연락처|이메일|email|phone|bankaccount(?:number)?|accountnumber|password|token|apikey|secret)$", re.I)


def guard(value, depth=0):
    if depth > 24:
        raise HTTPException(400, "저장 데이터의 구조가 너무 깊습니다.")
    if isinstance(value, dict):
        for key, child in value.items():
            if KEY.fullmatch(re.sub(r"[-_ ]", "", key)) and child not in ("", None):
                raise HTTPException(400, "개인정보·인증정보 항목은 제외하세요.")
            guard(key, depth+1)
            guard(child, depth+1)
    elif isinstance(value, list):
        for child in value:
            guard(child, depth+1)
    elif isinstance(value, str) and CONTACT.search(value):
        raise HTTPException(400, "개인정보 또는 인증정보로 보이는 값이 있습니다. 익명화한 뒤 다시 시도하세요.")
