"""One-turn speaking time for a delivered spoken document, never a rewrite."""
import re
from math import ceil

from galpi.backend.store import digest
from . import stages

# Calibrated on Korean reading samples. Count spaces for the author's target,
# but exclude them when estimating the spoken duration of the actual result.
_NORMAL, _SLOW = 300, 255
_DURATION = re.compile(
    r"(?<![\d.])(?:(?P<m>[0-9]{1,2})\s*분(?:[ \t]*(?P<s>[0-9]{1,2})\s*초)?|(?P<sec>[0-9]{1,4})\s*초)"
    r"(?!기|과|반기|의\s*(?:일|\d)|[대전후]반|간격|마다|까지|께|쯤|기준|대기)")
_SPEECH = r"(?:발언|말씀(?:자료)?|연설|인사말?|축사|축하말|기념사|신년사|환영사|격려사|개회사|폐회사|개막사|특강|낭독|발표|원고|시간\s*배정)"
_BEFORE = re.compile(_SPEECH + r"(?:\s*(?:시간|분량|길이|배정))?\s*(?:은|는|을|를|:|：|·|\()?\s*(?:약|총)?\s*$")
_AFTER = re.compile(r"\s*(?:짜리|간|분량의?|정도|내외|이내|동안[^.\n]{0,16}?)?\s*(?:" + _SPEECH + r"|배정|소개|안내|설명|모두발언|여는\s*말)")
_LENGTH = re.compile(r"(?:\d[\d,]*|한|두|세|네)\s*(?:글자|자|문장|줄|쪽|문단|페이지)(?=\s|$|[.,!?]|이내|내외|정도|이하|으로|로|만|분량)")


def _times(text, *, user=False):
    for m in _DURATION.finditer(text):
        left, right = text[max(0, m.start()-32):m.start()], text[m.end():m.end()+32]
        if re.search(r"(?:\d\s*시|\d:|[~∼–-]|\d\s*분\s*(?:에서|부터))\s*$", left) or re.match(
                r"\s*(?:[~∼–-]|부터|에서|이상|전\b|후\b|(?:이|가)?\s*아니라|말고|대신)", right):
            continue
        if not (_BEFORE.search(left) or _AFTER.match(right) or
                (user and re.match(r"\s+(?:[가-힣]+\s+){1,2}" + _SPEECH, right)) or
                (user and re.match(r"\s*(?:[.!?,]|$|분량|(?:내외|정도|이내|가량)(?=\s*(?:[.!?,]|$|로|에|작성|써))|(?:으)?로|에\s*맞)", right))):
            continue
        seconds = 60 * int(m['m'] or 0) + int(m['s'] or m['sec'] or 0)
        if 1 <= seconds <= 3600 and int(m['s'] or 0) < 60:
            yield seconds


def allocation(question, records):
    """Do not infer a time from a prior answer, tools, or an arbitrary meeting length."""
    values = set(_times(question, user=True))
    if not values:
        values = {n for record in records if 'blocks' in record
                  for p in record.get('passages', []) for n in _times(p.get('body', ''))}
    return values.pop() if len(values) == 1 else None


def apply(guide, proof, question, records):
    if proof.get("style") != "spoken" or proof.get("delivery") != "document":
        return guide
    seconds = allocation(question, records)
    if not seconds:
        return guide
    proof["speechTarget"] = seconds
    if _LENGTH.search(question) or stages.local_edit(question):
        return guide
    low, high = seconds * 250 // 60, seconds * 275 // 60
    hint = (f"낭독 분량 안내 · {seconds}초에 맞춰 인사부터 맺음말까지 공백 포함 약 {low}~{high}자로 작성한다. "
            "청중에게 꼭 필요한 사실과 조건을 먼저 담고, 시간과 글자 수는 원고에 쓰지 않는다.")
    if not guide.startswith(hint):
        guide = hint + "\n\n" + guide
    proof["deliveredSha256"] = digest(guide.encode())
    return guide


def record(receipts, answer):
    if any(r.get("writingSkills") or r.get("writingUnavailable") for r in receipts):
        return
    proofs = [r['writingSkill'] for r in receipts if r.get("writingSkill")]
    if len(proofs) != 1 or not answer:
        return
    proof = proofs[0]
    if proof.get("style") != "spoken" or proof.get("delivery") != "document":
        return
    text = re.sub(r"\[S\d+\]|[*_`#]", "", answer)
    count = len("".join(text.split()))
    if count:
        proof["speechTime"] = dict(normal=ceil(count*60/_NORMAL), slow=ceil(count*60/_SLOW))
