"""Collection-scoped public intake. No workspace or library identity is issued."""
import json
import re
import secrets
from threading import BoundedSemaphore
from fastapi import HTTPException
from . import form_ops, collection, collection_close, guest_edit, market_access, web_access
from .backend.store import digest, dump, uid, now
from .team_access import require

DEFAULTS = dict(external="guest", trial=False, minutes=120, people=50, mib=8, model="", calls=3, cents=500)

def rules(db, org=""):
    config = market_access.policy(db)["rules"]
    base = {**DEFAULTS, **config.get("", {}).get("intake", {})}
    local = config.get(org, {}).get("intake", {})
    order = ("guest", "member", "off")
    base["external"] = max(base["external"], local.get("external","guest"),key=order.index)
    if org and local:
        if local["model"] != base["model"]:
            base["model"] = ""
        for key in ("calls","people","mib","minutes","cents"):
            base[key] = min(base[key], local.get(key,base[key]))
        base["trial"] &= local["trial"]
    if market_access.recovering(db):
        base.update(external="off",trial=False,model="")
    return base

def lookup(db, name):
    row = db.execute("SELECT value FROM settings WHERE name=?", ("forms."+name,)).fetchone()
    return json.loads(row[0]) if row else {}

def put(db, name, value):
    db.execute("INSERT OR REPLACE INTO settings(name,value) VALUES(?,?)", ("forms."+name, dump(value)))

def organization(store,user):
    directory=getattr(store,"form_directory",None)
    return directory.organizations.get(user,"") if directory else ""

def active_member(db, store, account):
    # A retained document or team grant does not make a retired identity current.
    directory = getattr(store, "form_directory", None)
    institution = getattr(getattr(directory, "site", None), "institution", None)
    if institution and account not in institution.links.values():
        return False
    return bool(db.execute(
        """SELECT 1 FROM galpi_accounts WHERE workspace=? AND first_login IS NOT NULL
           AND NOT EXISTS (SELECT 1 FROM settings WHERE name=? AND value='1')""",
        (account, "work.suspended." + account),
    ).fetchone())


def check_member(db, store, account, login=""):
    if login:
        require(web_access.identify(db, login) == account, 401)
    require(active_member(db, store, account), 403)


def assert_live(db, job, store):
    require(not collection_close.receipt(db,job["id"]),423)
    require(str(job["deadline"]) >= collection.today().isoformat(),410)
    require(not db.execute("SELECT 1 FROM weekly_rounds WHERE job=?",(job["id"],)).fetchone(),403)
    check_member(db, store, job["manager"])

def options(db, job):
    return lookup(db,"options."+job)

def public_options(data):
    # Only the job manager receives groups, without email or browser identifiers.
    repeated=[[item["ordinal"] for item in claims] for claims in data.get("claims",{}).values() if len(claims)>1]
    expires=data.get("groupExpires")
    return dict(uploadOnly=bool(data.get("uploadOnly")),group=data.get("group","") if not expires or expires>now() else "",groupExpires=expires,duplicates=repeated,
                password=bool(data.get("verifier")),edition=data.get("edition",1))

def configure(store,user,job,data):
    action=data.get("action")
    require(action in ("issue","stop","mode"),422)
    password=data.get("password") or None
    require(password is None or isinstance(password,str) and 6<=len(password)<=64,422)
    verifier=guest_edit.password_hash(password)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        item=collection.managed(db,user,job)
        assert_live(db,item,store)
        state=options(db,job)
        require(public_options(state)["group"]==data.get("previous",""),409)
        if action=="mode":
            require(type(data.get("uploadOnly")) is bool,422)
            state["uploadOnly"]=data["uploadOnly"]
        else:
            if action=="issue":
                require(rules(db,organization(store,user))["external"]!="off",403)
            for target in state.pop("children",[]):
                doc=db.execute("SELECT doc FROM hwpx_targets WHERE id=? AND collection=?", (target,job)).fetchone()
                if doc and doc[0]:
                    guest_edit.revoke(db,doc[0])
                    db.execute("UPDATE hwpx_targets SET link_seed=NULL WHERE id=?",(target,))
                put(db,"retired."+target,True)
            form_ops.record(db,job,"public_issue" if action=="issue" else "public_revoke")
            state.update(groupExpires=guest_edit.deadline(data.get("days",7),data.get("until")), group=secrets.token_hex(32) if action=="issue" else "",verifier=verifier,failures=0,locked=0)
        put(db,"options."+job,state)
        return public_options(state)

def claim(store, user, data, browser="", *, login=""):
    job, group = data.get("job"), data.get("group")
    require(isinstance(job,str) and re.fullmatch(r"C[0-9a-f]{16}",job) and isinstance(group,str)
            and re.fullmatch("[0-9a-f]{64}", group),422)
    def check(db):
        item=db.execute("SELECT * FROM hwpx_collections WHERE id=?", (job,)).fetchone()
        state=options(db,job)
        require(item and secrets.compare_digest(group,state.get("group","")) and (not state.get("groupExpires") or state["groupExpires"]>now()),410)
        assert_live(db,item,store)
        if user:
            check_member(db, store, user, login)
        mode=rules(db,organization(store,item["manager"]))["external"]
        require(mode=="guest" or mode=="member" and user,403)
        require(state.get("locked",0)<=now(),429)
        return item,state
    with store.db() as db:
        item,state=check(db)
    password=data.get("password","")
    require(isinstance(password,str) and len(password)<=64,422)
    verifier=state.get("verifier")
    if verifier:
        require(guest_edit._slots.acquire(False),429)
        try:
            ok=guest_edit._matches(verifier,password)
        finally:
            guest_edit._slots.release()
        if not ok:
            with store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                _,state=check(db)
                state["failures"]=state.get("failures",0)+1
                if state["failures"]>=5:
                    state.update(locked=now()+60,failures=0)
                put(db,"options."+job,state)
            raise HTTPException(403)
    name,dept,email=[data.get(k) for k in ("name","dept","email")]
    require(all(isinstance(x,str) and x.isprintable() and x.strip() and len(x)<=64 for x in (name,dept,email))
            and collection.collection_roster.EMAIL.fullmatch(email),422)
    target=uid("A")
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        item,state=check(db)
        manager=item["manager"]
        ordinal=db.execute("SELECT coalesce(max(ordinal),-1)+1 FROM hwpx_targets WHERE collection=?",(job,)).fetchone()[0]
        require(ordinal<500,429)
        # Self-entered mail alone is never proof of identity. Cross-browser duplicates
        # are flagged only for the manager. No old link or identity is returned.
        identity=digest(dump([job,group,"member" if user else "guest",user or browser]).encode())
        email_key=digest(dump([job,email.casefold()]).encode())
        claims=state.setdefault("claims",{}).setdefault(email_key,[])
        if (user or browser) and data.get("acknowledgeDuplicate") is not True and any(
                prior["identity"]==identity for prior in claims):
            return dict(duplicate=True)
        claims.append(dict(ordinal=ordinal+1,identity=identity))
        label=f"{dept} · {name} (자기기입 {ordinal+1})"
        db.execute("INSERT INTO hwpx_targets(id,collection,ordinal,name) VALUES(?,?,?,?)",(target,job,ordinal,label))
        # Self-reported addresses must never become a verified identity or a resend address.
        put(db,"claim."+target,dict(email=email,account=user or "",confirmed=False))
        if state.get("latest"):
            put(db,"edition."+target,state["latest"])
        state.setdefault("children",[]).append(target)
        put(db,"options."+job,state)
    collection.provision(store,manager,job,target)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        _,state=check(db)
        require(target in state["children"],410)
        row=db.execute("SELECT doc,team FROM hwpx_targets WHERE id=?",(target,)).fetchone()
        return guest_edit.issue(db,row["team"],row["doc"],manager,verifier,until=state.get("groupExpires"))

def gate(db,doc,user,store,*,editor=False,login=""):
    item=db.execute("""SELECT c.*, t.id AS target FROM hwpx_targets t JOIN hwpx_collections c ON c.id=t.collection
        WHERE t.doc=? AND NOT EXISTS(SELECT 1 FROM weekly_rounds WHERE job=c.id)""",(doc,)).fetchone()
    if not item:
        return None
    assert_live(db,item,store)
    if user:
        check_member(db, store, user, login)
    opts=options(db,item["id"])
    org=organization(store,item["manager"])
    access=rules(db,org)
    require(access["external"]!="off" and (user or access["external"]=="guest"),403)
    require(not lookup(db,"retired."+item["target"]),410)
    claim_info=lookup(db,"claim."+item["target"])
    if claim_info.get("account"):
        require(user==claim_info["account"],403)
    replacement=lookup(db,"edition."+item["target"])
    if editor:
        require(not opts.get("uploadOnly") and not replacement,403)
    return dict(uploadOnly=bool(opts.get("uploadOnly")),replacement=replacement,org=org)

def replace(store,user,job,raw,expected):
    from .backend.extraction import MAX_UPLOAD,valid_empty_hwpx
    require(0<len(raw)<=MAX_UPLOAD and valid_empty_hwpx(raw),422)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        item=collection.managed(db,user,job)
        assert_live(db,item,store)
        state=options(db,job)
        require(expected==str(state.get("edition",1)),409)
        waiting=db.execute("""SELECT id FROM hwpx_targets t WHERE collection=? AND NOT EXISTS
              (SELECT 1 FROM hwpx_submissions WHERE target=t.id) AND NOT EXISTS
              (SELECT 1 FROM team_rooms WHERE doc=t.doc AND room IS NOT NULL)""",(job,)).fetchall()
        require(waiting,409)
        state["edition"]=state.get("edition",1)+1
        key=uid("F")
        db.execute("INSERT INTO galpi_form_packets(id,parent,kind,expires,metadata,content) VALUES(?,?,'edition',0,?,?)",
                   (key,job,dump(dict(edition=state["edition"],created=now())),raw))
        for r in waiting:
            put(db,"edition."+r[0],key)
        state["latest"]=key
        put(db,"options."+job,state)
        return dict(public_options(state),updated=len(waiting))

_export_slot = BoundedSemaphore(1)


def selected(bridge, user, job, ids, kind):
    # Bound in-memory copies per worker. A busy export can safely be retried.
    require(_export_slot.acquire(blocking=False), 429)
    try:
        return _selected(bridge, user, job, ids, kind)
    finally:
        _export_slot.release()


def _selected(bridge, user, job, ids, kind):
    import io
    import zipfile
    from .collection_compile import manifest,compile_ordered
    from .team_access import original
    require(type(ids) is list and 0<len(ids)<=100 and all(type(i) is str for i in ids)
            and len(set(ids))==len(ids) and kind in ("zip","hwpx"),422)
    def snapshot():
        with bridge.store.db() as db:
            db.execute("BEGIN")
            collection.managed(db,user,job)
            rows=[r for r in manifest(db,job) if r["source"] in ids]
            require(len(rows)==len(ids),409)
            return rows
    rows=snapshot()
    require(sum((bridge.store.file_dir/r["hash"]).stat().st_size for r in rows)<=96*1024**2,413)
    if kind=="hwpx":
        result=compile_ordered(bridge,rows)
        require(result.get("error")!="busy",429)
        require(not result.get("error"),422)
        data=result["hwpx"]
    else:
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,"w") as archive:
            for index,row in enumerate(rows,1):
                name=re.sub(r'[^\w .-]',"_",row["name"])[:80].strip(". ")
                archive.writestr(f"{index:03d}_{name}.hwpx",original(bridge.store,row))
        data=buf.getvalue()
    require(rows==snapshot(),409)
    return data
