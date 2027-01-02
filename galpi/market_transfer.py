"""Administrative handover of an exact publication, never a user's account."""
from . import plugin_store, market_inbox, tool_market_store as store
from .backend.store import uid
from .connectors import Problem
from .plugins import _Directory
from .writing import market_editions, personal


def _skill(db, key, version, previous, successor):
    edition, files = market_editions.read(db, key, version, live=True)
    if (not edition or edition["owner"] != previous or len(files) != len(edition["assets"])
            or not all(a["available"] for a in files)):
        raise Problem("게시 자료가 없거나 사용 승인이 철회됐습니다.", 409)
    old, new = "@account-"+previous, "@account-"+successor
    # Retain the editable copy, source permissions and private notebook for its
    # original owner. The new copy inherits the public ID and subscribers.
    private = uid("personal-")
    if not db.execute("""INSERT INTO galpi_writing_skills
            SELECT ?,owner,title,description,prompt,'private','',pin,cost,updated
            FROM galpi_writing_skills WHERE id=? AND owner=? RETURNING id""", (private,key,old)).fetchone():
        raise Problem("원본 소유자가 변경되었습니다.", 409)
    db.execute("UPDATE galpi_skill_assets SET skill=?,published=0 WHERE skill=?", (private,key))
    db.execute("DELETE FROM galpi_skill_people WHERE skill=?", (key,))
    from .onedit import skill_form
    if skill_form.enabled(db):
        db.execute("""INSERT INTO galpi_skill_forms SELECT ?,id,payload,mapping FROM galpi_skill_forms
                       WHERE skill=? AND id=(SELECT value::jsonb->'sharedForm'->>'id'
                       FROM settings WHERE name=?)""", (private,key,"galpi.skill.market."+key))
    for prefix in ("galpi.skill.market.", "studio.work."+old+".", "studio.layout.", "studio.links."):
        db.execute("UPDATE settings SET name=? WHERE name=?", (prefix+private, prefix+key))
    db.execute("DELETE FROM settings WHERE name=?", ("galpi.skill.manual."+key+"."+old,))
    # Handover must not opt either party into automatic selection.
    for skill, owner in ((private,old), (key,new)):
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", ("galpi.skill.manual."+skill+"."+owner,"1"))
    db.execute("DELETE FROM galpi_skill_additions WHERE skill=? AND owner=?", (key,new))
    db.execute("""UPDATE galpi_writing_skills SET owner=?,title=?,description=?,prompt=?,audience='private',
        team='',pin=?,cost=?,updated=? WHERE id=?""",
        (new,edition["title"],edition["description"],edition["prompt"],version,edition["cost"],edition["updated"],key))
    if edition["meta"]:
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", ("galpi.skill.market."+key,edition["meta"]))
    skill_form.prune(db,key)
    for asset in files:
        material = personal.copy_material(db, asset)
        # Asset IDs are unique across drafts. Preserve the old author's IDs in
        # their notebook, rotate the publication references atomically.
        fresh = uid()
        db.execute("INSERT INTO galpi_skill_assets VALUES(?,?,?,?,0,?,NULL,?)",
                   (fresh,key,asset["position"],asset["role"],asset["name"],material))
        db.execute("""UPDATE galpi_market_skill_assets SET id=?,source=NULL,material=?
            WHERE skill=? AND version=? AND id=?""", (fresh,material,key,version,asset["id"]))
        db.execute("UPDATE galpi_market SET assets=array_replace(assets,?,?) WHERE kind='skill' AND source=?",
                   (asset["id"],fresh,key))
    db.execute("UPDATE galpi_market_skills SET owner=? WHERE skill=? AND version=?", (successor,key,version))


def _plugin(registry, db, key, version, previous, successor):
    row = db.execute("""SELECT v.address FROM galpi_plugin_versions v JOIN galpi_plugins p ON p.id=v.plugin
        WHERE p.id=? AND p.owner=? AND v.version=?""", (key,previous,int(version))).fetchone()
    if (not row or store.blocked(db, key, int(version))
            or not _Directory(registry.site.plugins, db).allowed(successor, row[0])):
        raise Problem("차단 여부와 새 담당자의 내부 서비스 권한을 확인하세요.", 403)
    db.execute("""INSERT INTO galpi_market_custody(plugin,release,cutoff)
        SELECT ?,?,max(version) FROM galpi_plugin_versions WHERE plugin=?
        ON CONFLICT(plugin) DO UPDATE SET release=excluded.release,cutoff=excluded.cutoff""",
        (key,int(version),key))
    db.execute("UPDATE galpi_plugins SET recipients='{}',organizations='{}' WHERE id=?", (key,))
    # Revoke direct-only installations before assigning ownership. No implicit
    # installation, grant, or movement of work/data between accounts.
    plugin_store.revoke_market(db, key, registry.organizations)
    db.execute("DELETE FROM galpi_plugin_installs WHERE plugin=? AND account=?", (key,previous))
    db.execute("UPDATE galpi_plugins SET owner=?,latest=? WHERE id=?", (successor,int(version),key))


def transfer(registry, db, actor, payload, item, data, reason):
    key, kind, version = item["id"], item["kind"], item["version"]
    target, previous = data.get("account"), item.get("custodian")
    label = item["name"]
    if live := item.get("live"):
        if data.get("replaceReview") != live["version"] or not live.get("name"):
            raise Problem("신청을 종료하고 이전할 기존 게시본을 확인하세요.", 409)
        version, label = live["version"], live["name"]
    if (not previous or not isinstance(target,str) or target in (actor,previous)
            or data.get("confirm") is not True or data.get("previous") != previous
            or payload["members"].get(target,{}).get("org") != item["transferOrg"]):
        raise Problem("게시 중인 버전과 같은 기관의 다른 담당자를 확인하세요.", 403)
    if kind == "skill":
        _skill(db, key, version, previous, target)
    else:
        _plugin(registry, db, key, version, previous, target)
    db.execute("""UPDATE galpi_market SET owner=?,revision=revision+1,feedback='',plugin_review=NULL,skill_review=NULL
        WHERE kind=? AND source=?""", (target,kind,key))
    if kind == "skill":
        market_editions.prune(db,key)
    event = store.log_event(db, actor, "소유권 이전", kind, key, version, label, item["transferOrg"],
                            reason, revision=item["revision"]+1)
    db.execute("INSERT INTO galpi_market_transfers VALUES(?,?,?)", (event,previous,target))
    market_inbox.deliver(db,event)
