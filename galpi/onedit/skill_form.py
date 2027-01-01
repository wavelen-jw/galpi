"""Edition-bound sharing of reviewed, sanitized Studio forms."""
from collections import deque
from io import BytesIO
import json
from zipfile import ZipFile

from fastapi import Response

from ..backend.store import digest, dump
from . import layout_map, template_fill
from .share_form import (prepare, FILES, IMAGE, MAX_IMAGES, _image, _clean_xml, _details,
                         _numbering_text, _xml, _input_metadata, _fixed_text, _check_text)
from .policy import check, exact, fingerprint, ident, sha

GONE = "editor_shared_form_gone"
# Only immutable, digest-verified form IDs. Never retain source bytes or text.
_checked_ids: deque[str] = deque(maxlen=128)


def enabled(db):
    return bool(db.execute("SELECT 1 WHERE to_regclass('galpi_skill_forms') IS NOT NULL").fetchone())


def review_copy(raw, mapping):
    fixed, images = [], []
    with ZipFile(BytesIO(raw)) as src:
        for info in template_fill.checked_entries(src):
            if IMAGE.fullmatch(info.filename):
                _image(src.read(info), images, preview_only=True)
            elif info.filename.startswith("Contents/section"):
                _clean_xml(info.filename, src.read(info), {}, fixed, set())
            elif info.filename != "mimetype" and FILES.fullmatch(info.filename):
                _numbering_text(_xml(src.read(info)), fixed)
    return _details(mapping, "\n".join(fixed), images)


def _saved_form(db, owner, data):
    from ..writing import personal
    exact(data, "key sha256")
    item = personal._read(db, owner, ident(data["key"]), sha(data["sha256"]))
    check(item["owned"] and item.get("sharedForm"), "editor_skill_access", 403)
    return item["sharedForm"], read(db, item["key"], item["sharedForm"])


def current(db, owner, data):
    meta, saved = _saved_form(db, owner, data)
    return dict(meta=meta, **review_copy(*saved))


def picture(store, db, owner, data):
    """Only the author can inspect pixels outside the document's crop."""
    exact(data, "key sha256 formId index exclude")
    index = data["index"]
    check(type(index) is int and 0 <= index < MAX_IMAGES, "editor_input", 422)
    pin = dict(key=data["key"], sha256=data["sha256"])
    if data["exclude"] is None:
        meta, (raw, _) = _saved_form(db, owner, pin)
    else:
        raw, _, details = prepare_owned(store, db, owner, dict(pin, exclude=data["exclude"]))
        meta = details["meta"]
    check(meta["id"] == sha(data["formId"]), GONE, 409)
    with ZipFile(BytesIO(raw)) as src:
        pictures = [i for i in template_fill.checked_entries(src) if IMAGE.fullmatch(i.filename)]
        check(index < len(pictures), "editor_input", 422)
        image = src.read(pictures[index])
        if data["exclude"] is None:
            # A previously approved edition may use a legacy picture format.
            image = _image(image, [])
    return Response(image, media_type="image/png", headers={"Cache-Control": "private, no-store"})


def prepare_owned(store, db, owner, data) -> tuple[bytes, dict, dict]:
    from ..writing import personal
    exact(data, "key sha256 exclude" if "exclude" in data else "key sha256")
    item = personal._read(db, owner, ident(data["key"]), sha(data["sha256"]))
    check(item["owned"] and personal._account(owner), "editor_skill_access", 403)
    check(enabled(db), "editor_shared_form_upgrade", 503)
    row = db.execute("SELECT value FROM settings WHERE name=?", ("studio.layout."+item["key"],)).fetchone()
    check(row, GONE, 409)
    layout = json.loads(row[0])
    raw = layout_map.validate(store, db, owner, layout, preparing=True)
    exclude = data.get("exclude", [])
    content, mapping, details = prepare(raw, layout, exclude=exclude)
    return content, mapping, dict(details, excluded=sorted(exclude))


def save(store, db, owner, key, prior, checked, exclude=()):
    if not checked:
        check(not exclude, "editor_input", 422)
        return None
    check(prior and enabled(db), GONE, 409)
    old = prior.get("sharedForm")
    if old and old["id"] == checked and not exclude:
        read(db, key, old)
        return old
    raw, mapping, checkup = prepare_owned(store, db, owner, dict(key=key, sha256=prior["sha256"], exclude=exclude))
    check(checkup["meta"]["id"] == checked, GONE, 409)
    check(not checkup.get("overLimitPixels"), "editor_shared_form_pixels", 413)
    db.execute("""INSERT INTO galpi_skill_forms(skill,id,payload,mapping)
        VALUES(?,?,?,?) ON CONFLICT DO NOTHING""", (key, checked, raw, dump(mapping)))
    return checkup["meta"]


def prune(db, key):
    if enabled(db):
        # settings also contains plain text. A cast in a WHERE predicate
        # can run before the key filter when PostgreSQL changes join plans.
        # Only cast the single selected skill row. A missing pin must still
        # release the direct copy unless a market edition references it.
        db.execute("""DELETE FROM galpi_skill_forms f WHERE f.skill=?
          AND f.id IS DISTINCT FROM (SELECT value::jsonb->'sharedForm'->>'id'
              FROM settings WHERE name=?)
          AND NOT EXISTS (SELECT 1 FROM galpi_market_skills e WHERE e.skill=f.skill
              AND e.meta::jsonb->'sharedForm'->>'id'=f.id)""", (key, "galpi.skill.market."+key))


def read(db, key, form):
    row = db.execute("SELECT payload,mapping FROM galpi_skill_forms WHERE skill=? AND id=?",
                     (key, form["id"])).fetchone()
    check(row, GONE, 409)
    data, mapping = bytes(row[0]), json.loads(row[1])
    check(digest(data) == form["sha256"] and fingerprint([form["sha256"], mapping]) == form["id"], GONE, 409)
    # Old copies may predate the contact and input checks. Require a new
    # review if affected, never silently rewrite a previously approved file.
    if form["id"] not in _checked_ids:
        _check_text(dump(mapping))
        with ZipFile(BytesIO(data)) as src:
            for info in template_fill.checked_entries(src):
                if info.filename.startswith("Contents/section"):
                    root = _xml(src.read(info))
                    _input_metadata(root, existing=True)
                    _fixed_text(root, [])
                elif info.filename != "mimetype" and FILES.fullmatch(info.filename):
                    _numbering_text(_xml(src.read(info)), [])
        _checked_ids.append(form["id"])
    return data, mapping


def authorize(db, session, plan):
    """Grant only the already delivered skill edition, using today's ACL."""
    from ..writing import personal
    item = personal.check(db, session.owner, plan["sharedForm"], "manual")
    form = item.get("sharedForm")
    check(form and form["sha256"] == plan["originalHash"], GONE, 409)
    return form


def plan_open(store, db, session, data, plan):
    from ..writing import personal
    from . import review
    exact(data, "sessionId binding kind sharedForm title turn hash")
    check(type(data["title"]) is str and len(data["title"]) <= 128, "editor_filename", 422)
    turn = ident(data["turn"])
    text = review.answer(store, db, session, turn)
    check(sha(data["hash"]) == digest(text.encode()), "editor_changed", 409)
    row = db.execute("SELECT receipts,workspace FROM turns WHERE id=? AND owner=?", (turn, session.owner)).fetchone()
    check(row, GONE, 409)
    receipts = json.loads(row["receipts"] or "[]")
    methods = [r["writingSkill"] for r in receipts if r.get("writingSkill")]
    check(len(methods) == 1 and methods[0].get("kind") == "personal" and methods[0].get("sharedForm")
          and methods[0].get("delivery") not in ("revision", "multiple")
          and not any(r.get("writingSkills") or r.get("writingUnavailable") for r in receipts), GONE, 409)
    pin = dict(key=methods[0]["key"], sha256=methods[0]["sha256"])
    item = personal.check(db, session.owner, pin, "manual")
    check(item.get("sharedForm"), GONE, 409)
    plan.update(template="shared-form", turn=turn, hash=data["hash"], sharedForm=pin,
                scope=row["workspace"], originalHash=item["sharedForm"]["sha256"])
    return template_fill.build(store, db, session, plan)


def check_form(bridge, owner, data):
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from . import weekly
    from .form_check import _inputs

    exact(data, "mapping press" if type(data) is dict and "press" in data else "mapping")
    mapping, press = data["mapping"], data.get("press", False)
    check(type(press) is bool, "editor_input", 422)
    check(weekly._SLOTS.acquire(blocking=False), "editor_weekly_busy", 429)
    try:
        with bridge.store.db() as db:
            raw = layout_map.validate(bridge.store, db, owner, mapping)
        with TemporaryDirectory(prefix="galpi-form-check-") as temp:
            root = Path(temp)
            review = _inputs(root, raw, mapping, press)
            weekly._engine(bridge.assets, root)
            script = Path(__file__).with_name("form_check.mjs")
            (root / script.name).write_bytes(script.read_bytes())
            trials = weekly._worker(root, script.name)
        with bridge.store.db() as db:
            _, current = layout_map.read_source(bridge.store, db, owner, mapping["handle"], mapping.get("through") is not None)
            check(current == mapping["sha256"], "editor_changed", 409)
        return dict(trials=trials, review=review)
    finally:
        weekly._SLOTS.release()
