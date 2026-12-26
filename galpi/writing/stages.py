"""Separate the content and presentation of a selected document for one turn."""
from dataclasses import dataclass
import json
import re

from galpi.backend.store import dump, digest
from galpi.core.context import BOUNDARY
from .profiles import EDIT_BASIS

# Only expression units. Do not remove business quantities, field names or
# section topics. Keep the authoritative request intact for the final author.
_N = r"(?:[0-9]+|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)"
_PAGES = r"(?:쪽|페이지|매|[pP](?![A-Za-z]))"
_QUANTITY = re.compile(
    r"(?:(?:분량|길이)\s*(?:은|는|:)?\s*)?(?:[Aa]4(?:\s*용지)?\s*)?"
    r"(?P<count>" + _N + r")\s*(?P<unit>" + _PAGES + r"|문단|글자|자|줄|문장)"
    r"(?=\s|[.,·;!?]|$|이내|분량|정도|으로|로|만|까지|짜리|이하|내외|에\s*맞)"
    r"(?:\s*(?:이내|분량|내외|정도|이하|이상|까지|짜리|가량|안에))*(?:으로|로|만)?")
_SOURCE = re.compile(r"(?:붙임|원문|자료|첨부|파일|원본|제|참고|본문\s*중)\s*$")


def _output_size(m):
    """Ambiguous page references and item counts stay with the source."""
    left, right = m.string[max(0, m.start()-32):m.start()], m.string[m.end():m.end()+32]
    if (_SOURCE.search(left) or re.match(r"\s*(?:참조|참고|인용|발췌|에서|제외|[~–-])", right)
            or re.search(r"[\d.,~–-]$", left) or
            (m[0][0] in "한두세네다여일아열" and re.search(r"[가-힣]$", left))):
        return False
    if m["unit"] == "매":
        return bool(re.search(r"[Aa]4|분량|길이", m[0]) or re.match(r"\s*분량", right))
    return True


_TABLE = re.compile(
    r"(?<![가-힣])(?:(비교|요약|대조|일정|현황)\s*)?표(?:를|는|가)?\s*(?:정확히\s*)?"
    + r"(?:하나|둘|" + _N + r"\s*(?:개|장))(?:만|씩)?(?:으로|로)?")
_LAYOUT = re.compile(
    r"(?:목차|장\s*제목|소제목|제목|본문|부제|기호|들여쓰기)(?:는|은|을|를)?\s*(?:#{1,4}|앞에|뒤에|맨\s*위에|맨\s*아래에|굵게|가운데\s*정렬|생략)|"
    r"(?<!\S)[○ㅇ□※●■◆•]+(?:[·→/ >-]+[○ㅇ□※●■◆•]+)*(?:\s*기호)?(?:로|를)?|"
    r"(?:\d+|한|두|세)\s*칸\s*들여쓰기?|들여쓰기?\s*(?:\d+|한|두|세)\s*칸")
_LOCAL = re.compile(
    r"(?:문단|문장|표현|제목|오탈자|맞춤법|오타|어투|어미|항목|문구|셀|숫자|날짜|기호|띄어쓰기|부분)(?:을|를)\s*(?:다시\s*)?(?:수정|다듬|윤문|교정|고쳐|고치|바꿔|바꾸|교체|삭제|정정|손봐|손질|보완)|"
    r"부분\s*(?:수정|윤문|교정|편집)|나머지.{0,24}(?:유지|그대로|건드리|바꾸지)|"
    r"(?:만|만을|만은|한정해|한해서|범위\s*내에서)\s*(?:다시\s*)?(?:수정|다듬|윤문|교정|고쳐|고치|바꿔|바꾸|교체|삭제|정정|손봐|손질|재작성|보완|추가|줄여)|"
    r"(?:문단|문장|표현|제목|오탈자|맞춤법|오타|어투|어미|항목|문구|셀|숫자|날짜|기호|띄어쓰기|부분)만(?![가-힣])|"
    r"\b(?:only (?:edit|revise|change|replace)|(?:edit|change|revise|replace) only)\b", re.I)


def local_edit(question):
    if re.search(r"(?:전체|전면|처음부터)\s*(?:를\s*)?(?:다시\s*쓰|다시\s*작성|재작성|개편)", question):
        return False
    return bool(_LOCAL.search(question) or re.search(
        r"(?:만(?![가-힣])|오타|오탈자|맞춤법|(?:\d+번?|첫|마지막)\s*(?:항목|문단|장|절|표|행|열))"
        r"[^.!?\n]{0,32}(?:바꿔|바꾸|고쳐|고치|수정|정정|교정|삭제|교체|다듬|윤문)", question))


def content_question(question):
    def task(m):
        kind = m[1] or ""
        return kind + ("해서" if kind in ("비교", "대조", "요약") else "")
    text = _TABLE.sub(task, question)
    text = re.sub(r"비교\s*표(?:로|를|는)?(?![가-힣])", "비교", text)
    text = _QUANTITY.sub(lambda m: "" if _output_size(m) else m[0], text)
    text = _LAYOUT.sub("", text)
    text = re.sub(r"(?<![가-힣])(?:표(?:로|를|는)|개조식(?:으로)?|목차(?:는|를)?|들여쓰기|기호로)(?![가-힣])", "", text)
    text = re.sub(r"(?:첫|두|세|네|\d+)\s*번째\s*(?:문단|장|절)(?:에는|에)(?!서)", "", text)
    if text == question:
        return question
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"([.!?])\s*[,，.]+", r"\1 ", text)
    text = re.sub(r"(비교|대조|요약)해서(?=\s*(?:[.!?]|$))", r"\1해 주세요", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\s+([,.!?])", r"\1", text).strip(" ,") or "자료를 바탕으로 요청 문서의 내용을 작성해 주세요."


def one_page(question):
    for m in _QUANTITY.finditer(question):
        if m["count"] in {"한", "1"} and re.fullmatch(_PAGES, m["unit"]) and _output_size(m):
            if not re.match(r"(?:을|에)?\s*(?:넘|이상|제한 없|아니)", question[m.end("unit"):]):
                return True
    return False


def _references(value, cite):
    if isinstance(value, list):
        return [_references(v, cite) for v in value]
    if isinstance(value, dict):
        return {k: _references(v, cite) for k, v in value.items()
                if k != "ref" or cite or not isinstance(v, str) or not re.fullmatch(r"S\d+", v)}
    return value


def _visible(item, cite):
    """Only text already in the admitted view, never opaque items or media."""
    if item.get("role") not in ("user", "assistant"):
        return None
    content = item.get("content", "")
    if isinstance(content, str):
        return dict(role=item["role"], content=content)
    parts = []
    for p in content:
        if p.get("type") != "input_text":
            continue
        text = p["text"]
        if text.startswith(BOUNDARY):
            try:
                data = json.loads(text[len(BOUNDARY):])
            except ValueError:
                pass
            else:
                text = BOUNDARY + dump(_references(data, cite))
        parts.append(dict(type="input_text", text=text))
    return dict(role=item["role"], content=parts) if parts else None


@dataclass(frozen=True)
class Plan:
    key: str
    content: str
    method: str

    def record(self, proof):
        proof.update(singlePass=False, deliveredSha256=digest(self.content.encode()),
                     formatSha256=digest(self.method.encode()))

    def compose(self, items, question, draft, info):
        cite = bool(re.search(r"\[S\d+\]", draft) or
                    re.search(r"출처|인용|근거\s*(?:번호|표시|표기)|각주|참고\s*문헌|\bcit(?:e|ation)", question, re.I))
        current = max(i for i, v in enumerate(items) if v.get("role") == "user")
        prior = [msg for v in items[:current] if (msg := _visible(v, cite))]
        # Current attachment records and authorised results, not the tool
        # exchange, prior reasoning, hidden history or a fresh database read.
        records = []
        for p in items[current]["content"][:-1]:
            if p.get("type") == "input_text" and p["text"].startswith(BOUNDARY):
                records.extend(json.loads(p["text"][len(BOUNDARY):]))
        reads = {v["call_id"] for v in items[current+1:] if v.get("type") == "function_call"
                 and v.get("name") in ("read", "search", "search_in", "related")}
        for v in items[current+1:]:
            if v.get("type") == "function_call_output" and v.get("call_id") in reads:
                try:
                    body = json.loads(v["output"])
                except (ValueError, TypeError):
                    continue
                if isinstance(body, (dict, list)) and not (isinstance(body, dict) and "error" in body):
                    records.append({"retrieved": body})
        data = _references(records, cite)
        parts = []
        if data:
            parts.append(dict(type="input_text", text=BOUNDARY + dump(data)))
        parts.append(dict(type="input_text", text=question))
        instructions = (
            "앞의 원고를 사람이 검토할 최종 문서로 편집한다. 사용자 원요구와 최신 정정이 우선이다. "
            "핵심 판단과 근거, 사실·수치·결정 상태·예외를 살리면서 중복을 삭제하고 순서·소제목·문체·표를 다시 구성한다. "
            "문서 본문만 출력한다. 표는 머리행·구분선·자료행의 열 수를 맞춘다.\n" + self.method)
        if one_page(question):
            info["onePage"] = True
        if info.get("onePage") and self.key in ("policy-report", "public-report"):
            instructions += (
                "\n원래 용도를 지키며 한/글 한 쪽으로 편집한다. 한 쪽의 제목·여백·문단 간격을 감안한다. "
                "사용자가 다른 형식을 지정하지 않았다면 ## 문서 제목 아래 바로 ○ **(소제목)** 내용(괄호 유지)으로 시작하고 "
                "장 제목과 도입·맺음말을 생략한다. "
                "표가 들어가면 비교 수치와 차이는 짧은 셀에만 쓰고 표 밖의 지면은 하위 항목까지 합쳐 본문 약 8줄로 잡는다. "
                "불릿마다 하나의 요점만 약 50자로 압축한다. 두 줄을 넘기는 부연은 덜고, "
                "판단에 꼭 필요한 조건은 별도의 짧은 하위 항목으로 분리한다. 같은 기호는 연속 세 개까지로 하고, 불릿을 합쳐 긴 문단을 만들지 않는다.")
        info.update(method=self.key, referenceMode="links" if cite else "text",
                    sourceChars=len(dump(data)) if data else 0, instructionsSha256=digest(instructions.encode()))
        return prior + [dict(role="user", content=parts), dict(role="assistant", content=draft),
                        dict(role="user", content=instructions)]


def plan(item, guide):
    intro = item["title"] + "\n" + item.get("inputs", "")
    if item["key"] == "reference":
        # The binding forbids adopting instructions or facts from the example.
        intro += "\n" + guide
    if item["key"] == "policy-report":
        intro += (
            "\n자료에서 상위 목적과 결정할 쟁점, 실행 제약을 찾아 현행의 영향과 원인을 구분한다. "
            "필요한 대안은 누가 무엇을 바꾸면 어떤 결과가 생기는지, 선택과 조정의 근거까지 구체화한다.")
    content = (EDIT_BASIS + "\n" + intro +
               "\n업무의 목적과 독자에 맞는 원고를 작성한다. 서식은 이후에 적용한다. "
               "원자료의 주체·수치·단위·예외와 최신 정정을 지키고 확정 조건과 새 제안을 구별한다. "
               "근거를 요청하지 않았다면 채팅용 인용 번호는 생략한다.")
    return Plan(item["key"], content, guide)


def delivered_document(answer):
    # Only an empty shell or a standalone acknowledgement. Never compare the
    # draft's length, numeric values or citation multiplicities to the output.
    body = re.sub(r"(?m)^\s*#{1,6}[ \t]+.*$", "", answer)
    body = re.sub(r"\[S\d+\]|[*#\x60|\s.。!~…○□※-]", "", body)
    return bool(re.search(r"\w", body) and not re.fullmatch(
        r"(?:(?:네|예|알겠습니다)[,，]?)?(?:네|예|알겠습니다|ok|done|confirmed|"
        r"(?:요청하신대로|요청하신|말씀하신대로|요청대로|해당)?"
        r"(?:기획보고서|보고서|내용|문서|요청|원고|서식|사항|변경사항|결과|최종안){0,3}(?:을|를|에|이|가)?"
        r"(?:맞춰|맞게|다시)?(?:확인|정리|작성|반영|적용|수정|처리|편집|재구성|준비|완료)"
        r"(?:완료)?(?:했습니다|하였습니다|됐습니다|되었습니다|입니다|해드렸습니다|했어요|하겠습니다|드렸습니다)?)", body, re.I))
