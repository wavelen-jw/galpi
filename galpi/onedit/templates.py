"""Pins to original HWPX editions. A pin is never a content or model-transfer grant."""
import json
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from galpi.backend.store import uid
from ..workspace import label, linked
from ..writing.profiles import PROFILES


SCHEMA = """
CREATE TABLE IF NOT EXISTS galpi_templates(
    handle TEXT PRIMARY KEY, source TEXT NOT NULL, method TEXT NOT NULL, workspace TEXT NOT NULL,
    UNIQUE(source,method,workspace));
CREATE TRIGGER IF NOT EXISTS galpi_forget_template AFTER DELETE ON sources
    BEGIN DELETE FROM galpi_templates WHERE source=old.id; END;
CREATE TRIGGER IF NOT EXISTS galpi_move_template AFTER UPDATE OF workspace ON galpi_work_files
    WHEN new.workspace<>old.workspace BEGIN DELETE FROM galpi_templates WHERE source=old.source; END;
CREATE TRIGGER IF NOT EXISTS galpi_detach_template AFTER DELETE ON galpi_work_files
    BEGIN DELETE FROM galpi_templates WHERE source=old.source; END;
CREATE TRIGGER IF NOT EXISTS galpi_scope_template AFTER INSERT ON galpi_work_files
    BEGIN DELETE FROM galpi_templates WHERE source=new.source AND workspace<>new.workspace; END;
"""

LIST = """SELECT t.handle,s.id,s.name,s.version,t.method,t.workspace,s.status AS extraction
          FROM galpi_templates t JOIN sources s ON s.id=t.source
          LEFT JOIN galpi_work_files f ON f.source=t.source
          WHERE s.owner=? AND (f.source IS NULL OR (f.workspace<>'' AND f.workspace=t.workspace))"""


def press_layout(db, source):
    """Read just the indexed header geometry of an authorized edition.

    This is a hint for composing a *new* document, never an edit address.
    Unknown or sparse positions can still be chosen manually. No caller receives
    body, logos, old dates, contact details or instructions from these blocks.
    """
    cells={}
    for row in db.execute("""SELECT structure,substr(body,1,32) AS label FROM blocks
                            WHERE source=? ORDER BY n LIMIT 20""", (source,)):
        try:
            cell=json.loads(row["structure"]).get("cell")
            if not cell:
                continue
            t=cell["table"]
            if t not in (1,2):
                break
            pos=t,int(cell["row"]),int(cell["col"])
            size=(int(cell.get("rowSpan",1)),int(cell.get("colSpan",1)))
            if pos in cells:
                return None
            caption=""
            if pos in ((1,0,1),(2,0,0)):
                caption="".join(row["label"].split())
                if caption.startswith("**") and caption.endswith("**"):
                    caption=caption[2:-2]
            cells[pos]=(size,caption)
        except (TypeError,KeyError,ValueError,AttributeError):
            return None
    if (cells.get((1,0,1), (None,None))[1]!="보도자료" or
            cells.get((2,0,0), (None,None))[1]!="보도시점"):
        return None
    shape={(r,c):size for (t,r,c),(size,_) in cells.items() if t==2}
    if shape in ({(0,0):(2,1),(0,1):(1,1),(1,1):(1,1)},
                 {(0,0):(1,1),(0,1):(1,1),(1,1):(1,1)}):
        return "split"
    if shape=={(0,0):(1,1),(0,1):(1,1)}:
        return "joint"
    if shape=={(0,c):(1,1) for c in range(4)}:
        return "edition"
    return None


def describe(db, row):
    pin=dict(row)
    if pin.pop("extraction") == "failed":
        pin["frontOnly"] = True
    if pin["method"]=="press-release":
        layout=press_layout(db,pin["id"])
        if layout:
            pin["layout"]=layout
    return pin


def action(store, db, owner, name, data):
    from .policy import check, exact, ident, record
    if name == "template-remove":
        exact(data, "handle")
        db.execute("""DELETE FROM galpi_templates WHERE handle=? AND source IN
                      (SELECT id FROM sources WHERE owner=?)""", (ident(data["handle"]), owner))
        return {"removed": True}
    exact(data, "workspace" if name=="templates" else "workspace method source")
    scope=data["workspace"]
    check(type(scope) is str and len(scope)<=200, "editor_template", 422)
    scope=label(scope)
    if name=="templates":
        # Constant LIST query; template and workspace keys are bound.
        # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        items = [describe(db,row) for row in db.execute(LIST+" AND t.workspace=? ORDER BY t.rowid DESC", (owner, scope))]
        from ..writing.link_status import editions
        states = editions(db, owner, {item["id"] for item in items})
        for item in items:
            if item["id"] in states:
                item["edition"] = states[item["id"]]
        by_handle = {row["handle"]: row for row in items if row["method"] == "document"}
        if by_handle:
            for skill, raw in db.execute("""SELECT w.id, s.value FROM galpi_writing_skills w
                JOIN settings s ON s.name='studio.layout.' || w.id WHERE w.owner=?""", (owner,)):
                layout = json.loads(raw)
                if layout["handle"] in by_handle:
                    by_handle[layout["handle"]].setdefault("bindings", {})[skill] = layout
        return items
    method=ident(data["method"])
    check(method in PROFILES or method in ("document", "document-grid"),"editor_template",422)
    db.execute("BEGIN IMMEDIATE")
    file=record(db,owner,ident(data["source"]))
    check(linked(db,file["id"]) in ("",scope),"different_work_scope")
    check(Path(file["name"]).suffix.casefold()==".hwpx" and (
          file["status"] in ("extracted","partial") or (method=="document" and front_only(file))),
          "editor_template",422)
    # Do not trust an extension, or open untrusted content here. Onedit's own
    # checked-open and the API's immutable file hash remain required at use time.
    try:
        with ZipFile(store.file_dir/file["hash"]) as z:
            keys=z.namelist()
            check(all(keys.count(k)==1 for k in ("Contents/header.xml","Contents/section0.xml")),
                  "editor_template",422)
    except (OSError,BadZipFile,ValueError):
        check(False,"editor_template",422)
    values=(file["id"],method,scope)
    db.execute("INSERT OR IGNORE INTO galpi_templates VALUES(?,?,?,?)",(uid("tpl"),*values))
    # Constant LIST query; template and workspace keys are bound.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    return describe(db,db.execute(LIST+" AND t.source=? AND t.method=? AND t.workspace=?", (owner,*values)).fetchone())


def validate(db, session, plan):
    """A template must still be the chosen edition when the native editor opens it."""
    from .policy import check
    pin=plan.get("template")
    if not pin:
        return
    if plan.get("sharedForm"):
        from . import skill_form
        method = skill_form.authorize(db, session, plan)
    else:
        # Constant LIST query; template and workspace keys are bound.
        # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        row=db.execute(LIST+" AND t.source=? AND t.handle=?",(session.owner,plan["source"],pin)).fetchone()
        check(row and row["workspace"]==plan["scope"],"editor_template_gone",409)
        if row["extraction"] == "failed":
            check(row["method"] == "document" and type(plan.get("through")) is int, "editor_template", 422)
        method = row["method"]
    turn=db.execute("""SELECT c.head,t.workspace FROM active_chats c LEFT JOIN turns t
        ON t.id=c.head AND t.owner=c.owner WHERE c.owner=? AND c.id=?""",
        (session.owner,session.chat)).fetchone()
    check(turn and (not turn["head"] or turn["workspace"]==plan["scope"]),"different_work_scope")
    return method


def front_only(file):
    # An oversized XML tree in an annex need not prevent reuse of the first
    # paragraphs. Never treat a failed source as extracted or searchable.
    return file["status"] == "failed" and json.loads(file["warnings"]) == ["xml_structure_limit"]
