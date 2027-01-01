"""Import the last bundled editions once. New registrations use public market pins only."""
import json

from ..tool_market_store import PUBLISHER, ensure_publisher, publisher_name
from ..backend.store import digest, dump, now
from . import directory, market_editions, personal, preferences, stages

SELECTION = "galpi.signup.skills.v1"
MIGRATION = "galpi.skills.import.v1"
SEEN = "galpi.signup.skills.applied."


def _value(db, key):
    row = db.execute("SELECT value FROM settings WHERE name=?", (key,)).fetchone()
    return json.loads(row[0]) if row else {}


def _claim(db, key):
    return db.execute("INSERT INTO settings(name,value) VALUES(?,'{}') ON CONFLICT DO NOTHING RETURNING name",
                      (key,)).fetchone()


def _edition(item, config):
    key = directory.published_key(item["key"])
    prompt = stages.plan(item, "", system_draft=True, config=config).serialize().strip()
    meta = dict(documentStyle=item["style"], tags=item["aliases"], outputType=item["title"])
    description = config.get("purpose_" + item["key"], item["description"])
    pin = digest(dump([key, item["title"], description, prompt, meta]).encode())
    return key, prompt, meta, description, pin


# Only the unmodified public editions. Do not overwrite edited guides,
# withdrawn publications, private copies or different pins.
_SPOKEN_V6 = "c673e8696730eac1aa5f246c25f72c6472fa8fa3eee725561f942a8b9fe7cd32"
_SPOKEN_V7 = "e78c9a645e5ea9eb0f0621ea5b46aba9f85c0679381a35391ae36ad03f93900f"
_SPOKEN_V8 = "a9ab55aeefbab803c6cfbedf4c834e424d931377ff3b3e43327c5b45f9ca5e68"
_SPOKEN_V9 = "dcb49019b7ae096ec46564f2bd4c7317809f0b95fa5844b20a4d93e99bc2fafd"
_SPOKEN_V10 = "fa4fa027ea05e4c5c7ec4b37e7715b35a20283ed2fbfc270ff409565b61c5036"
_SPOKEN_V11 = "1da17d4b9bd52d28b697c0dda084557900284b891b69f0e97b8245908e403b78"
_SPOKEN_UPGRADE = "galpi.skills.spoken.v11.final"
_PRESS_V10 = "cb49faf0fa87f1b0df35006976943df18f6f037b22bae72de023052bd41f1151"
_PRESS_UPGRADE = "galpi.skills.press.v11"
_REPORT_V22 = "86a2f112e1de3e8efd77c29df40d315e500be8db0325df773303df693011254c"
_REPORT_V23 = "b73b18aed17d4c59458821b00e1ea17b5453c5a5e8ff6db9dd7fdf2d5396984d"
_REPORT_V24 = "2b6f3565b55d7858f088b3d4d326a1408976c3aa5a10aa8b2f88049c25513558"
_REPORT_V25 = "aab9dd99f60c0656c19912276068279afc3b315111c6fa78fcfb6f2f51d38517"
_REPORT_V26 = "93ed4aa041e5eaa177bd5479d75a377bbab3d82696cc82b0ea0c447e9c992208"
_REPORT_V27 = "afaff47c61de0f1a443258bc04405e2a0cba1bab7a1cfc7af2743211560a44c4"
_REPORT_V28 = "68a08da2938f99db62f0fcdfadde73b5c61093c0d94c999a5cc5588e269877c8"
_REPORT_V29 = "658c637a8a5a2688cfb0da5289292980018e0bdc75c4ec68934e66eac26d7869"
_REPORT_UPGRADE = "galpi.skills.report.v32"


def _upgrade_public(db, source, previous_pins):
    mapping = _value(db, MIGRATION)
    prev = mapping.get(source, {})
    old = prev.get("sha256")
    if old not in previous_pins:
        return
    item = next(i for i in directory.entries() if i["key"] == source)
    key, prompt, meta, description, pin = _edition(item, {})
    if key != prev["key"] or not db.execute("""SELECT 1 FROM galpi_market m
        JOIN galpi_writing_skills w ON w.id=m.source AND w.pin=m.version
        WHERE m.kind='skill' AND m.source=? AND m.version=? AND m.owner=? AND w.owner=?
        AND m.status='public' AND m.scope='all' AND cardinality(m.assets)=0 AND m.skill_review IS NULL
        FOR UPDATE OF m,w""", (key, old, PUBLISHER, "@account-"+PUBLISHER)).fetchone():
        return
    _replace_public(db, mapping, source, item, prompt, meta, description, pin)


def _replace_public(db, mapping, source, item, prompt, meta, description, pin):
    """Caller must lock the service's current, unencumbered public edition first."""
    prev = mapping[source]
    key, old = prev["key"], prev["sha256"]
    db.execute("""UPDATE galpi_writing_skills SET description=?,prompt=?,pin=?,cost=?,updated=? WHERE id=?""",
               (description, prompt, pin, personal.guide_cost(prompt, False), now(), key))
    db.execute("UPDATE settings SET value=? WHERE name=?", (dump(meta), "galpi.skill.market."+key))
    market_editions.capture(db, PUBLISHER, key, pin, [])
    db.execute("""UPDATE galpi_market SET version=?,tags=?,revision=revision+1
        WHERE kind='skill' AND source=?""", (pin, item["aliases"], key))
    db.execute("UPDATE galpi_skill_additions SET pin=? WHERE skill=? AND pin=?", (pin, key, old))
    prev["sha256"] = pin
    db.execute("UPDATE settings SET value=? WHERE name=?", (dump(mapping), MIGRATION))
    db.execute("SELECT name FROM settings WHERE name=? FOR UPDATE", (SELECTION,))
    picks = _value(db, SELECTION)
    if picks.get(key) == old:
        db.execute("UPDATE settings SET value=? WHERE name=? AND value=?",
                   (dump({**picks, key: pin}), SELECTION, dump(picks)))
    market_editions.prune(db, key)


def _publish(db):
    config = _value(db, "galpi.instructions.v1").get("overrides", {})
    ensure_publisher(db)
    mapping = {}
    for item in directory.entries():
        if item.get("operation"):
            continue
        old = item["key"]
        key, prompt, meta, description, pin = _edition(item, config)
        db.execute("""INSERT INTO galpi_writing_skills(id,owner,title,description,prompt,audience,team,pin,cost,updated)
            VALUES(?,?,?,?,?,'private','',?,?,?)""", (key, "@account-"+PUBLISHER, item["title"], description,
            prompt, pin, personal.guide_cost(prompt, False), now()))
        db.execute("INSERT INTO settings(name,value) VALUES(?,?)", ("galpi.skill.market."+key, dump(meta)))
        market_editions.capture(db, PUBLISHER, key, pin, [])
        db.execute("""INSERT INTO galpi_market(kind,source,owner,version,revision,status,scope,org,field,tags,example,created)
            VALUES('skill',?,?,?,1,'public','all','',?,?,?,?)""",
            (key, PUBLISHER, pin, item["field"], item["aliases"], item["example"], now()))
        mapping[old] = dict(key=key, sha256=pin, old=item["sha256"])
    db.execute("UPDATE settings SET value=? WHERE name=?", (dump(mapping), MIGRATION))
    db.execute("INSERT INTO settings(name,value) VALUES(?,?)",
               (SELECTION, dump({v['key']: v['sha256'] for v in mapping.values()})))
    return mapping


def eligible(db):
    # Never grant attachments, connectors or scoped shares at signup.
    return {r[0]: (r[1], r[2], publisher_name(r[3], r[4])) for r in db.execute("""
        SELECT m.source,m.version,s.title,m.owner,a.display_name FROM galpi_market m
        JOIN galpi_market_skills s ON (s.skill,s.version,s.owner)=(m.source,m.version,m.owner)
        JOIN galpi_accounts a ON a.workspace=m.owner
        JOIN galpi_writing_skills w ON w.id=m.source AND w.owner='@account-'||a.workspace
        WHERE m.kind='skill' AND m.status='public' AND m.scope='all' AND cardinality(m.assets)=0
        AND (a.first_login IS NOT NULL OR a.workspace=?) AND NOT EXISTS (
          SELECT 1 FROM settings WHERE name='work.suspended.'||m.owner AND value='1')
        AND coalesce(s.meta::jsonb->>'connection','')='' ORDER BY s.title,m.source""", (PUBLISHER,))}


def ensure(db, home):
    if not market_editions.ready(db) or db.execute(
            "SELECT 1 FROM settings WHERE name IN (?,?,?,?) HAVING count(*)=4",
            (SEEN+home, _SPOKEN_UPGRADE, _PRESS_UPGRADE, _REPORT_UPGRADE)).fetchone():
        return
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    if _claim(db, MIGRATION):
        mapping = _publish(db)
        # Existing members inherit their own previous choices, never a later signup policy.
        for old, spec in mapping.items():
            key, pin = spec["key"], spec["sha256"]
            db.execute("""INSERT INTO galpi_skill_additions(owner,skill,pin)
                SELECT id,?,? FROM users WHERE id LIKE '@account-%' AND NOT EXISTS
                (SELECT 1 FROM settings WHERE name=?||id) ON CONFLICT DO NOTHING""",
                (key, pin, preferences.REMOVED+old+"."))
            for flag in (preferences.PREFIX, preferences.REMOVED):
                db.execute("""INSERT INTO settings(name,value) SELECT ?||id,'1' FROM users
                    WHERE id LIKE '@account-%' AND EXISTS(SELECT 1 FROM settings WHERE name=?||id)
                    ON CONFLICT DO NOTHING""", (flag+key+".", flag+old+"."))
            db.execute("""INSERT INTO galpi_market_pins(account,kind,source)
                SELECT account,kind,? FROM galpi_market_pins WHERE kind='skill' AND source=?
                ON CONFLICT DO NOTHING""", (key, old))
            db.execute("DELETE FROM galpi_market_pins WHERE kind='skill' AND source=?", (old,))
        db.execute("""INSERT INTO settings(name,value) SELECT ?||id,'1' FROM users
            WHERE id LIKE '@account-%' ON CONFLICT DO NOTHING""", (SEEN,))
    if _claim(db, _SPOKEN_UPGRADE):
        _upgrade_public(db, "speaking-notes", (_SPOKEN_V6, _SPOKEN_V7, _SPOKEN_V8,
                                              _SPOKEN_V9, _SPOKEN_V10, _SPOKEN_V11))
    if _claim(db, _PRESS_UPGRADE):
        _upgrade_public(db, "press-release", (_PRESS_V10,))
    if _claim(db, _REPORT_UPGRADE):
        _upgrade_public(db, "policy-report", (_REPORT_V22, _REPORT_V23, _REPORT_V24,
                                              _REPORT_V25, _REPORT_V26, _REPORT_V27, _REPORT_V28,
                                              _REPORT_V29))
    if _claim(db, SEEN+home):
        picks = _value(db, SELECTION)
        for key, (pin, _, _) in eligible(db).items():
            if picks.get(key) == pin:
                preferences.register(db, home, key, True, shared_pin=pin)


def resolve(db, spec):
    """Bridge old pins only. Ordinary edition and permission checks still follow."""
    if not isinstance(spec, dict) or set(spec) != {"key", "sha256"} or not isinstance(spec["key"], str):
        return spec
    if spec["key"].startswith("personal-"):
        return spec
    record = _value(db, MIGRATION).get(spec["key"])
    if record and record["old"] == spec["sha256"]:
        return dict(key=record["key"], sha256=record["sha256"])
    return spec


def selection(store, revision=None, selected=()):
    """A change of publication or selection invalidates an open administrator form."""
    from fastapi import HTTPException
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE" if revision is not None else "BEGIN")
        if not market_editions.ready(db):
            raise HTTPException(503)
        picks = _value(db, SELECTION)
        options = eligible(db)
        token = digest(dump([picks, options]).encode())
        if revision is not None:
            if revision != token or not set(selected) <= options.keys():
                raise HTTPException(409, "skill_selection_changed")
            replacement = {key: options[key][0] for key in selected}
            changed = db.execute("UPDATE settings SET value=? WHERE name=? AND value=?",
                                 (dump(replacement), SELECTION, dump(picks)))
            if changed.rowcount != 1:
                raise HTTPException(409, "skill_selection_changed")
        return token, picks, options
