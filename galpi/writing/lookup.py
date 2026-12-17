"""A single, read-only method lookup per tool call. No search or source grants."""
import json

from fastapi import HTTPException

from chatnext.runtime import limits, schema
from chatnext.store import digest, dump

from . import builtin, catalog, PROFILES
from .profiles import REVISION


def previous_key(store, row, target, methods):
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
                if (used.get("kind") == "builtin" and used.get("delivery") != "revision" and key in methods
                        and used.get("sha256") == methods[key]["sha256"]):
                    return key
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
            description = ("새 문서 작성·유형 전환에 필요한 작성법을 결과물별로 선택합니다. "
                           "일반 질의, 검토나 원문의 범위만 수정할 때는 보통 조회할 필요가 없습니다. ")
            props["scope"] = {"type": "string", "enum": ["document", "revision", "multiple"],
                              "description": "전체 한 편, 일부 수정, 여러 문서 중 이번 요청 범위. 일부 수정은 공통 원칙만."}
        else:
            description = ("문서 작성·수정에 필요한 작성법을 요청한 결과물별로 조회합니다. 일반 질문·검토에는 불필요합니다. "
                           "참고자료의 종류가 아닌 이번 결과물을 기준으로 선택합니다. ")
        description += " ".join(f"{k}({m['title']}): {m['description']}" for k, m in self.methods.items())
        previous = previous_key(store, row, target, self.methods)
        if previous:
            description += f" 지정한 원문의 작성 이력은 {previous}입니다. 이번 요청이 우선입니다."
        return schema("writing_method", description, props)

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
        if scope == "revision":
            guide = REVISION
            proof = dict(proof, delivery=scope, deliveredSha256=digest(guide.encode()))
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

    def record(self, receipts):
        if self.delivered:
            methods = list(self.delivered.values())
            if len(methods) == 1:
                receipts[-1]["writingSkill"] = methods[0]
            else:
                receipts[-1]["writingSkills"] = methods
        if self.failed or any(r.get("name") == "writing_method" and r.get("outcome") != "returned"
                              for r in receipts):
            receipts[-1]["writingUnavailable"] = True
