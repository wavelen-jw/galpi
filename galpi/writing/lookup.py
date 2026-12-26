"""A single, read-only method lookup per tool call. No search or source grants."""
import json

from fastapi import HTTPException

from galpi.backend.runtime import limits, schema
from galpi.backend.store import digest, dump

from . import builtin, catalog, PROFILES
from .profiles import EDIT_BASIS, EDIT_SCOPE, POLICY_FOLLOWUP, REVISION, SHORTEN


def previous_method(store, row, target, methods):
    """An explicit answer or an exact saved edition, never 'last skill in this chat'."""
    if not target:
        return None
    with store.db() as db:
        rows = store.admitted(db, row["owner"], row["parent"], row["epoch"],
                              row["provider"], row["workspace"])
        for prior in rows:
            if prior["id"] != target or prior["access"] != "raw":
                continue
            for receipt in reversed(json.loads(prior["receipts"])):
                used = receipt.get("writingSkill") or {}
                key = used.get("key")
                if (used.get("kind") == "builtin" and used.get("delivery") not in ("revision", "multiple") and key in methods
                        and used.get("sha256") == methods[key]["sha256"]):
                    return key, prior["answer"]
                if (receipt.get("reportMethodSha256") and "policy-report" in methods
                        and receipt["reportMethodSha256"] == methods["policy-report"]["sha256"]):
                    return "policy-report", prior["answer"]
            # An unmarked historical answer can still be edited. Its markup
            # alone is not proof that a particular method was used.
            return None, prior["answer"] or ""
    return None


class Lookup:
    def __init__(self, *, scoped=False):
        self.scoped = scoped
        self.methods = {}
        self.failed = False
        self.returned = {}
        self.delivered = {}
        self.reserve = 0
        self.target = None
        self.report_source = None
        self.edit_guide = None
        self.report_title = None
        self.report_body = None

    def offer(self, store, row, target):
        self.target = target
        try:
            self.methods = {m["key"]: m for m in catalog() if m["key"] in PROFILES}
        except HTTPException:
            # A missing library must not take ordinary chat or evidence lookup down.
            self.failed = True
            return None
        self.reserve = 1024 + max(limits(dump(builtin(m, "auto", single_pass=True)[0])) for m in self.methods.values())
        props = {"method": {"type": "string", "enum": list(self.methods)}}
        if self.scoped:
            description = ("작성할 문서의 작성법을 본문 작성 전에 선택합니다. 기획보고서를 새로 쓰거나 전체를 보강·재구성할 때는 policy-report의 document를 이용합니다. "
                           "자료를 참고해 새 원고를 쓰면 document입니다. 일반 질의·검토·부분 수정에는 보통 조회가 필요 없습니다. 기존 문안의 일부만 고쳐 전문을 돌려주는 경우도 부분 수정입니다. ")
            props["scope"] = {"type": "string", "enum": ["document", "revision", "multiple"],
                              "description": "document는 새 원고 한 편(짧은 발언문 포함)·전면 보강·재구성, revision은 기존 문안 자체의 요약·일부 수정에만 사용, multiple은 여러 문서."}
        else:
            description = ("문서 작성·수정에 필요한 작성법을 요청한 결과물별로 조회합니다. 일반 질문·검토에는 불필요합니다. "
                           "이번에 작성할 결과물을 기준으로 선택합니다. 기존 문안의 일부를 고쳐 전문을 돌려줄 때도 원래 구성을 유지합니다. ")
        source = target or (row["parent"] if row else None)
        previous, original = previous_method(store, row, source, self.methods) or (None, "")
        if previous == "policy-report":
            # remaining() replaces this description once the guide carries the same rule.
            description += EDIT_BASIS
            self.report_source = source
            self.edit_guide = POLICY_FOLLOWUP
            first, _, body = original.strip().partition("\n")
            first = first.strip()
            if first.startswith("## "):
                self.report_title = first
                self.report_body = body.strip()
        elif source:
            if not previous and original.lstrip().startswith("## ") and "\n### " in original and "\n○ " in original:
                self.report_source = source
                self.edit_guide = SHORTEN
            description += EDIT_SCOPE + (
                " 기존 문안의 축약·부분 수정은 현재 원문으로 바로 처리하고, 새 작성법이 필요할 때만 조회합니다. "
                if self.scoped else " 이미 제공된 작성법과 원자료가 충분하면 다시 조회하지 않습니다. "
            )
        description += "주민 공지·일반 안내문은 기본 문서로 작성합니다. press-release는 언론용 보도자료에만 사용합니다. "
        description += " ".join(f"{k}({m['title']}): {m['description']}" for k, m in self.methods.items())
        if target and previous:
            description += f" 지정한 원문의 작성 이력은 {previous}입니다. 이번 요청이 우선입니다."
        return schema("writing_method", description, props)

    def annotate(self, frames):
        # Keep the convention with its admitted answer, never the current user message.
        source = self.report_source
        if source:
            for frame in reversed(frames[:-1]):
                if frame.source == source and frame.answer:
                    frame.records.append(dict(report_style=self.edit_guide, source=source))
                    break

    def read(self, args):
        scope = None
        if self.scoped and type(args) is dict and "scope" in args:
            args = dict(args)
            scope = args.pop("scope")
            if scope not in ("document", "revision", "multiple"):
                return {"error": "unknown_writing_scope"}
        if (type(args) is not dict or set(args) != {"method"} or type(args["method"]) is not str
                or args["method"] not in self.methods):
            return {"error": "unknown_writing_method"}
        key = args["method"]
        # All authoring methods share the same revision guidance. A later request
        # for the full method can still succeed after that short guidance.
        for prior in (*self.delivered.values(), *self.returned.values()):
            if prior["key"] == key and prior.get("delivery") != "revision":
                return {"writing_method": key, "already_provided": True, "not_a_source": True}
            if scope == "revision":
                return {"scope": scope, "already_provided": True, "not_a_source": True}
        try:
            current = next(x for x in catalog() if x["key"] == key)
        except (HTTPException, StopIteration):
            return {"error": "writing_method_unavailable"}
        if current != self.methods[key]:
            return {"error": "writing_method_changed"}
        guide, proof = builtin(current, "auto", single_pass=scope in ("revision", "multiple")
                               or bool(self.target and scope != "document"))
        if scope is not None:
            proof["delivery"] = scope
        if scope == "revision":
            guide = REVISION
            proof["deliveredSha256"] = digest(guide.encode())
        value = dict(writing_method=key, version=proof["version"], style=proof["style"],
                     not_a_source=True, guidance=guide)
        if scope is not None:
            value["scope"] = scope
        self.returned[dump(value)] = proof
        return value

    def observe(self, items):
        # A returned string can still be replaced by a context-budget error.
        # Only credit the exact result in a subsequent successful model request.
        for item in items:
            if item.get("type") == "function_call_output":
                proof = self.returned.get(item["output"])
                if proof:
                    self.delivered[proof["key"]] = proof
        # Only coalesce calls in the same batch. A truncated result may be retried.
        self.returned.clear()

    def remaining(self, tools):
        """Offer only undelivered methods, retaining other document types and tools."""
        from copy import deepcopy
        full = {k for k, proof in self.delivered.items() if proof.get("delivery") != "revision"}
        menu = []
        for tool in tools:
            if tool.get("name") != "writing_method":
                menu.append(tool)
                continue
            updated = deepcopy(tool)
            props = updated["parameters"]["properties"]
            keys = [k for k in props["method"]["enum"] if k not in full]
            if not keys:
                continue
            props["method"]["enum"] = keys
            if "scope" in props:
                props["scope"]["enum"] = ["document", "multiple"]
            updated["description"] = "이미 받은 작성법은 그대로 사용합니다. 다른 결과물이 필요할 때만 선택합니다. " + " ".join(
                f"{k}({self.methods[k]['title']})" for k in keys)
            menu.append(updated)
        return menu

    def record(self, receipts, answer):
        # A full copy after a local edit keeps the source's presentation, not
        # a fictitious skill call. Never apply it to a snippet or other method.
        revision = (self.delivered.keys() == {"policy-report"}
                    and self.delivered["policy-report"].get("delivery") == "revision")
        # A title-only edit retains the same document even though its title changed.
        title, _, body = answer.strip().partition("\n")
        if (self.report_title and not self.failed and (not self.delivered or revision)
                and title.strip().startswith("## ")
                and (title.strip() == self.report_title or body.strip() == self.report_body)
                and "\n### " in answer and "\n○ " in answer):
            from ..onedit.context import REPORT_STYLE
            receipts[-1].update(presentation=REPORT_STYLE, reportMethodSha256=self.methods["policy-report"]["sha256"])

        if self.delivered:
            methods = list(self.delivered.values())
            if len(methods) == 1:
                receipts[-1]["writingSkill"] = methods[0]
            else:
                receipts[-1]["writingSkills"] = methods
        if self.failed or any(r.get("name") == "writing_method" and r.get("outcome") != "returned"
                              for r in receipts):
            receipts[-1]["writingUnavailable"] = True
