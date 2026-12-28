"""A single, read-only method lookup per tool call. No search or source grants."""
import json

from fastapi import HTTPException

from galpi.backend.runtime import limits, schema
from galpi.backend.store import digest, dump

from . import builtin, catalog, PROFILES
from . import stages
from .profiles import (EDIT_BASIS, EDIT_SCOPE, PURPOSES, SELECT, REVISION, SHORTEN,
                       REMAINING, TARGET_PRIORITY, policy_followup)


# The former planning report used the same layout. Only read this pin from
# admitted history; a new selection must always match the current catalog.
_REPORT_V19 = "944cf8a44f0698ba5c5e2825f6eca29b8b39ed6e5d49671eb567cf994cc5fac9"


_PREVIOUS_STYLES = {
    "policy-report": (_REPORT_V19, "1f74213a42786911df033b5367a8e2d817d0dbf5eef95a76727adf8a894fc2c3",
                      "5420844e7d5fe833a95279e5f45dda5ac1ed2e702c8935832180bdc02969ab5a"),
    "event-plan": ("0d9c1e02b2952a64c1885d67264d26c4f9a371f7ba60e3f045aa9028f6af79cd",),
}


def _known_guide(methods, key, pin):
    return key in methods and (
        pin == methods[key]["sha256"] or pin in _PREVIOUS_STYLES.get(key, ())
    )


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
                if (used.get("kind") == "builtin" and used.get("delivery") not in ("revision", "multiple")
                        and _known_guide(methods, key, used.get("sha256"))):
                    return key, prior["answer"]
                if _known_guide(methods, "policy-report", receipt.get("reportMethodSha256")):
                    return "policy-report", prior["answer"]
            # An unmarked historical answer can still be edited. Its markup
            # alone is not proof that a particular method was used.
            return None, prior["answer"] or ""
    return None


class Lookup:
    @classmethod
    def for_model(cls, model):
        return cls(scoped=bool(model and model.scoped_writing), concise=bool(model and model.compact_first))

    def __init__(self, *, scoped=False, concise=False):
        self.concise = concise
        self.scoped = scoped
        self.plans = {}
        self.system_draft = False
        self.config = {}
        self.local_edit = False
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
        self.reserve = 1024 + max(limits(dump(builtin(m, "auto")[0])) for m in self.methods.values())
        props = {"method": {"type": "string", "enum": list(self.methods)}}
        source = target or (row["parent"] if row else None)
        previous, original = previous_method(store, row, source, self.methods) or (None, "")
        if previous == "policy-report":
            self.report_source = source
            self.edit_guide = self.config.get("followup", policy_followup(method_only=self.concise))
            first, _, body = original.strip().partition("\n")
            first = first.strip()
            if first.startswith("## "):
                self.report_title = first
                self.report_body = body.strip()
        elif source and not previous and original.lstrip().startswith("## ") and "\n### " in original and "\n○ " in original:
            self.report_source = source
            self.edit_guide = self.config.get("shorten", SHORTEN)

        if self.concise:
            description = self.config.get("select", SELECT)
            for key, item in self.methods.items():
                description += f"\n{key} {item['title']} - {self.config.get('purpose_' + key, PURPOSES[key])}"
        else:
            description = self._full_description(props, source, previous)
        if target and previous:
            description += f" 지정한 원문의 작성 이력은 {previous}입니다. " + self.config.get("target_priority", TARGET_PRIORITY)
        return schema("writing_method", description, props)

    def _full_description(self, props, source, previous):
        description = ("요청한 결과물의 용도와 형식에 맞는 작성법이 있을 때만 본문 작성 전에 조회합니다. "
                       "맞는 유형이 없거나 일반 질의·검토·부분 수정이면 바로 답합니다. "
                       "일부를 고쳐 전문을 돌려줄 때도 나머지 원문과 서식을 유지합니다. ")
        if self.scoped:
            props["scope"] = {"type": "string", "enum": ["document", "revision", "multiple"],
                              "description": "document는 새 원고 한 편 또는 전면 보강·재구성, revision은 기존 문안 요약·일부 수정, multiple은 여러 문서."}
        if previous == "policy-report":
            description += EDIT_BASIS
        elif source:
            description += EDIT_SCOPE + (
                " 기존 문안의 축약·부분 수정은 현재 원문으로 바로 처리하고, 새 작성법이 필요할 때만 조회합니다. "
                if self.scoped else " 이미 제공된 작성법과 원자료가 충분하면 다시 조회하지 않습니다. "
            )
        description += " ".join(f"{k}({m['title']}): {m['description']}" for k, m in self.methods.items())
        return description

    def annotate(self, frames):
        # Keep the convention with its admitted answer, never the current user message.
        source = self.report_source
        if source:
            for frame in reversed(frames[:-1]):
                if frame.source == source and frame.answer:
                    frame.records.append(dict(report_style=self.edit_guide, source=source))
                    break

    def read(self, args):
        # One method can cover several pieces. Delivery controls the
        # local author/format flow, not the number of requested documents.
        scope = None
        if self.concise:
            scope = "revision" if self.local_edit else "document"
        elif self.scoped and type(args) is dict and "scope" in args:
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
                duplicate = {"already_provided": True, "not_a_source": True}
                if not self.concise:
                    duplicate["scope"] = scope
                return duplicate
        try:
            current = next(x for x in catalog() if x["key"] == key)
        except (HTTPException, StopIteration):
            return {"error": "writing_method_unavailable"}
        if current != self.methods[key]:
            return {"error": "writing_method_changed"}
        guide, proof = builtin(current, "auto")
        if scope in ("document", "multiple") and self.local_edit:
            scope = "revision"
        # Two distinct document methods in one request cannot share a final
        # layout. Restore the first convention on the combined authoring call.
        previous = [self.plans[p["key"]] for p in (*self.delivered.values(), *self.returned.values())
                    if p.get("delivery") == "document" and p["key"] != key]
        if previous and scope in ("document", "multiple"):
            scope = "multiple"
            if self.system_draft:
                combined = stages.plan(current, guide, system_draft=True, config=self.config)
                guide = "\n다른 문서의 작성법\n".join(p.content + "\n" + p.method for p in [combined, *previous])
            else:
                guide += "\n다른 문서의 작성법\n" + "\n".join(builtin(self.methods[p.key], "auto")[0] for p in previous)
            proof.update(singlePass=True, deliveredSha256=digest(guide.encode()))
        if scope == "document":
            plan = stages.plan(current, guide, system_draft=self.system_draft, config=self.config)
            plan.record(proof)
            self.plans[key] = plan
            guide = plan.content
        if scope is not None:
            proof["delivery"] = scope
        if scope == "revision":
            guide = self.config.get("revision_guide", REVISION)
            proof["deliveredSha256"] = digest(guide.encode())
        value = dict(writing_method=key, version=proof["version"], style=proof["style"],
                     not_a_source=True, guidance=guide)
        if scope is not None and not self.concise:
            value["scope"] = scope
        self.returned[dump(value)] = proof
        return value

    def deliveries(self, items):
        """Preview intact results for token counting without committing a delivery."""
        if not self.returned:
            return self.delivered
        found = self.delivered.copy()
        for item in items:
            if item.get("type") == "function_call_output":
                proof = self.returned.get(item["output"])
                if proof:
                    found[proof["key"]] = proof
        return found

    def observe(self, items):
        self.delivered.update(self.deliveries(items))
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
            updated["description"] = self.config.get("remaining", REMAINING) + " " + " ".join(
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
                # No single document was sent to a formatter.
                receipts[-1]["writingSkills"] = [
                    dict(m, singlePass=True, delivery="multiple") if m.get("delivery") == "document" else m
                    for m in methods]
        if self.failed or any(r.get("name") == "writing_method" and r.get("outcome") != "returned"
                              for r in receipts):
            receipts[-1]["writingUnavailable"] = True
