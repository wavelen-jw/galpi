"""Operations editor for the service publisher's existing live text-only skills."""
from dataclasses import replace
import json

from fastapi import HTTPException

from . import market_access, tool_market_store
from .backend.store import digest, dump
from .writing import directory, market_editions, stages, starters


def _parts(prompt, description, style, config):
    plan = stages.from_prompt(prompt, style)
    if not plan or plan.serialize() != prompt or plan.compression:
        raise HTTPException(409, "이 판본의 작성 단계를 확인해 주세요.")
    fields = dict(purpose=description, content=plan.content,
                  shape=plan.method.removeprefix("## 출력 서식\n").strip() if plan.single_pass else plan.method)
    fields["editing"] = config.get("editing", plan.finish)
    fields["delivery"] = config.get("delivery", "single" if plan.single_pass else "two")
    return plan, fields


def schema(item):
    _, prompt, _, description, _ = starters._edition(item, {})
    _, parts = _parts(prompt, description, item["style"], {})
    groups = {"first": {"purpose": ("자동 선택 설명", parts["purpose"], 240)},
              "draft": {"content": ("집필 지침", parts["content"], 4000)}}
    groups["layout"] = {"editing": ("편집 원칙", parts["editing"], 4000)}
    groups["layout"]["shape"] = ("출력 서식", parts["shape"], 4000)
    return groups


def publication(store, item, actor, revision=None, values=None):
    """No user drafts, reviews, attachments or private copies are editable here."""
    source = item["key"]
    key = directory.published_key(source)
    publisher = starters.PUBLISHER
    with store.db() as db:
        writing = values is not None
        db.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
        if not market_editions.ready(db) or market_access.recovering(db):
            return None
        if writing:
            db.execute("SELECT name FROM settings WHERE name=? FOR UPDATE", (starters.MIGRATION,))
        mapping = starters._value(db, starters.MIGRATION)
        record = mapping.get(source, {})
        if record.get("key") != key:
            return None
        row = db.execute("""SELECT s.prompt,s.description,s.version,m.revision,s.meta FROM galpi_market m
            JOIN galpi_market_skills s ON (s.skill,s.version,s.owner)=(m.source,m.version,m.owner)
            JOIN galpi_writing_skills w ON w.id=s.skill AND w.owner='@account-'||m.owner AND w.pin=s.version
            JOIN settings t ON t.name='galpi.skill.market.'||s.skill AND t.value=s.meta
            WHERE m.kind='skill' AND m.owner=? AND m.source=? AND m.version=? AND m.scope='all'
              AND m.status='public' AND m.skill_review IS NULL AND cardinality(m.assets)=0
              AND w.title=s.title AND w.description=s.description AND w.prompt=s.prompt
              AND NOT EXISTS (SELECT 1 FROM galpi_skill_assets WHERE skill=m.source)
              AND NOT EXISTS (SELECT 1 FROM settings WHERE name='work.suspended.'||m.owner AND value='1')
            """ + (" FOR UPDATE OF m,w,t" if writing else ""), (publisher, key, record["sha256"])).fetchone()
        if not row:
            return None
        prompt, description, old, number, metadata = row
        meta = json.loads(metadata)
        config = meta.pop("processing", {})
        if meta != starters._edition(item, {})[2]:
            return None
        token = digest(dump([key, old, number]).encode())
        try:
            plan, current = _parts(prompt, description, item["style"], config)
        except HTTPException:
            return None
        if not writing:
            return current, token
        if token != revision:
            return None
        if values["delivery"] not in ("single", "two"):
            raise HTTPException(400)
        if values["delivery"] == "two" and current["delivery"] == "single" and not getattr(store, "document_editor", None):
            raise HTTPException(422, "missing_editor")
        # Include operating choices in the edition hash; no mutable, site-wide override.
        settings = {}
        if (values["delivery"] == "single") != plan.single_pass:
            settings["delivery"] = values["delivery"]
        if plan.single_pass and (values["delivery"] == "two" or values["editing"] != plan.finish):
            settings["editing"] = values["editing"]
        if settings:
            meta["processing"] = settings
        method = values["shape"]
        if plan.single_pass:
            method = "## 출력 서식\n\n" + method
        edited = replace(plan, content=values["content"], finish=values["editing"],
                         method=method).serialize()
        description = values["purpose"]
        if (len(edited) + (len(values["editing"]) if plan.single_pass and values["delivery"] == "two" else 0) > 4000
                or _parts(edited, description, item["style"], settings)[1] != values):
            raise HTTPException(422, "skill_format")
        pin = digest(dump([key, item["title"], description, edited, meta]).encode())
        if pin != old:
            starters._replace_public(db, mapping, source, item, edited, meta, description, pin)
            tool_market_store.log_event(db, actor, "공개 지침 수정", "skill", key, pin, item["title"],
                                        scope="전체 회원", revision=number+1)
            number += 1
        return digest(dump([key, pin, number]).encode())


def live_modes(store, skills):
    """Small read-only overview; never fetch member prompts, usage or attachments."""
    with store.db() as db:
        if not market_editions.ready(db) or market_access.recovering(db):
            return {}
        mapping = starters._value(db, starters.MIGRATION)
        live = {r[0]: json.loads(r[1] or "{}") for r in db.execute("""
            SELECT m.source, s.meta FROM galpi_market m JOIN galpi_market_skills s
            ON (s.skill,s.version,s.owner)=(m.source,m.version,m.owner)
            WHERE m.kind='skill' AND m.owner=? AND m.status='public' AND m.scope='all'
            AND NOT EXISTS (SELECT 1 FROM settings WHERE name='work.suspended.'||m.owner AND value='1')
            """, (starters.PUBLISHER,))}
        return {key: live[spec["key"]].get("processing", {}).get(
            "delivery", "single" if skills[key]["singlePass"] else "two")
            for key, spec in mapping.items() if key in skills and spec["key"] in live}
