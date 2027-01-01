"""Separate the content and presentation of a selected document for one turn."""
from dataclasses import dataclass
import json
import re

from galpi.backend.store import dump, digest
from galpi.core.context import BOUNDARY
from .profiles import REPORT_DRAFT, REPORT_SHAPE, FINISH, author_guide, draft_key

# Layout hints only affect the finisher. Never rewrite a user's request
# based on units that may also describe substantive business conditions.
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


_LOCAL = re.compile(
    r"(?:문단|문장|표현|제목|오탈자|맞춤법|오타|어투|어미|항목|문구|셀|숫자|날짜|기호|띄어쓰기|부분)(?:을|를)\s*(?:다시\s*)?(?:수정|다듬|윤문|교정|고쳐|고치|바꿔|바꾸|교체|삭제|정정|손봐|손질|보완)|"
    r"부분\s*(?:수정|윤문|교정|편집)|나머지.{0,24}(?:유지|그대로|건드리|바꾸지)|"
    r"(?:만|만을|만은|한정해|한해서|범위\s*내에서)\s*(?:다시\s*)?(?:수정|다듬|윤문|교정|고쳐|고치|바꿔|바꾸|교체|삭제|정정|손봐|손질|재작성|보완|추가|줄여)|"
    r"\b(?:only (?:edit|revise|change|replace)|(?:edit|change|revise|replace) only)\b", re.I)


_PART_ONLY = re.compile(r"(?:문단|문장|표현|제목|오탈자|맞춤법|오타|어투|어미|항목|문구|셀|숫자|날짜|기호|띄어쓰기|부분)만(?![가-힣])")


def local_edit(question):
    from galpi.backend.request_models import intent
    question, _ = intent(question)
    if re.search(r"(?:전체|전면|처음부터)\s*(?:를\s*)?(?:다시\s*쓰|다시\s*작성|재작성|개편)", question):
        return False
    # A bare unit with a count can constrain new writing. Explicit edit
    # verbs must still see the complete request, including that count.
    spans = {m.end() for m in _QUANTITY.finditer(question)
             if m["unit"] in ("문장", "문단") and _output_size(m)
             and not re.search(r"(?:선택한|기존|앞|첫|뒤|끝|마지막|해당)\s*$", question[max(0, m.start()-32):m.start()])}
    if any(m.end() not in spans for m in _PART_ONLY.finditer(question)):
        return True
    return bool(_LOCAL.search(question) or re.search(
        r"(?:만(?![가-힣])|오타|오탈자|맞춤법|(?:\d+번?|첫|마지막)\s*(?:항목|문단|장|절|표|행|열))"
        r"[^.!?\n]{0,32}(?:바꿔|바꾸|고쳐|고치|수정|정정|교정|삭제|교체|다듬|윤문)", question))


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
    finish: str = FINISH
    compression: str = ""  # Optional fourth section in previously saved personal skills.
    single_pass: bool = False

    @property
    def writing(self):
        return self.content + "\n" + self.method if self.single_pass and self.method else self.content

    def serialize(self):
        if self.single_pass:
            return self.writing
        from .definition import STEPS
        return "\n".join(f"## {name}\n{value}" for name,value in zip(
            STEPS, (self.content, self.finish, self.method, self.compression)) if value)

    def record(self, proof):
        proof.update(singlePass=self.single_pass, deliveredSha256=digest(self.writing.encode()),
                     formatSha256=digest(self.method.encode()))

    def compose(self, items, question, draft, info, *, isolated=False):
        cite = bool(re.search(r"\[S\d+\]", draft) or
                    re.search(r"출처|인용|근거\s*(?:번호|표시|표기)|각주|참고\s*문헌|\bcit(?:e|ation)", question, re.I))
        prior, data = ([], []) if isolated or self.key == "policy-report" else self._context(items, cite)
        parts = []
        if data:
            parts.append(dict(type="input_text", text=BOUNDARY + dump(data)))
        parts.append(dict(type="input_text", text=question))
        instructions = self.finish + "\n" + self.method
        if isolated:
            # The dedicated editor receives only the question and draft.
            instructions += "\n사용자가 직접 지정한 출력 형식과 제외 조건은 서식 예시보다 우선한다. 표를 제외하라고 한 경우 항목과 수치를 본문이나 목록에 보존한다."
        if one_page(question):
            info["onePage"] = True
        if info.get("onePage") and self.compression:
            instructions += "\n" + self.compression
        info.update(method=self.key, referenceMode="links" if cite else "text",
                    sourceChars=len(dump(data)) if data else 0, instructionsSha256=digest(instructions.encode()))
        return prior + [dict(role="user", content=parts), dict(role="assistant", content=draft),
                        dict(role="user", content=instructions)]

    @staticmethod
    def _context(items, cite):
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
        return prior, _references(records, cite)


DRAFT_ROLE = "이번 단계에서는 내용에 집중한다. 분량과 서식은 다음 단계에서 적용한다."


def plan(item, guide, *, system_draft=False, report_draft=REPORT_DRAFT, config=None):
    if system_draft and item.get("starterPrompt"):
        # Resolve built-ins through the same edition parser as Studio and saved skills.
        base = from_prompt(item["starterPrompt"], item["style"])
        if base is None:
            raise ValueError("invalid starter prompt")
        config = config or {}
        key = item["key"]
        draft = report_draft if key == "policy-report" else base.content
        return Plan(key, config.get(draft_key(key), draft), config.get("format_" + key, base.method),
                    config.get("finish", base.finish), base.compression,
                    base.single_pass)
    content = report_draft if system_draft and item["key"] == "policy-report" else author_guide(item)
    layout = item.get("principles", REPORT_SHAPE)
    if item["key"] == "reference":
        # Only the server's role binding is trusted, never the example's instructions.
        content += "\n" + guide
        layout = guide
    if not system_draft and not item.get("singlePass"):
        content += "\n" + DRAFT_ROLE
    key = item["key"]
    config = config or {}
    return Plan(key, config.get(draft_key(key), content), config.get("format_" + key, layout),
                config.get("finish", FINISH), single_pass=bool(item.get("singlePass")))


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


def from_prompt(prompt, style):
    """Parse only the author's saved text, never the content of connected sources."""
    from fastapi import HTTPException
    from .definition import STEPS
    if style in ("press", "spoken"):
        if style == "spoken" and prompt.startswith("## 1차 집필\n"):
            # Existing copies keep their writing and delivery rules, without the old editor.
            parts = re.split(r"^## (1차 집필|2차 편집|출력 서식)[ \t]*$", prompt, flags=re.M)
            if tuple(parts[1::2]) == STEPS[:3]:
                prompt = parts[2].strip() + "\n## 출력 서식\n" + parts[6].strip()
        content, sep, layout = prompt.partition("\n## 출력 서식")
        if not sep and style == "press":
            return None
        key = "press-release" if style == "press" else "speaking-notes"
        return Plan(key, content, sep.lstrip("\n")+layout, compression="", single_pass=True)
    if style != "public-report":
        return None
    fields = re.split(r"^## (1차 집필|2차 편집|출력 서식|한 쪽 분량)[ \t]*$", prompt, flags=re.M)
    if fields[0].strip() or tuple(fields[1::2]) not in (STEPS[:3], STEPS) or not all(x.strip() for x in fields[2::2]):
        raise HTTPException(422, "editor_writing_selection")
    content, finish, method, *legacy = (v.strip() for v in fields[2::2])
    return Plan("policy-report", content, method, finish, legacy[0] if legacy else "")
