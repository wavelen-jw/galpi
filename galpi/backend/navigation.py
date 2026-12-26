"""Materialized per-owner list keys; no transcript or user data in cursors."""

import json

SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_nav(
 chat TEXT PRIMARY KEY, owner TEXT NOT NULL, section TEXT NOT NULL DEFAULT 'recent',
 pin INTEGER, manual INTEGER, recent INTEGER NOT NULL, tie INTEGER NOT NULL,
 bucket TEXT AS (CASE WHEN pin IS NULL THEN section ELSE 'pinned' END),
 pos INTEGER AS (coalesce(pin,manual,recent)));
CREATE INDEX IF NOT EXISTS nav_page ON chat_nav(owner,bucket,pos,tie,chat);
CREATE TABLE IF NOT EXISTS nav_revision(owner TEXT PRIMARY KEY, n INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS nav_new AFTER INSERT ON chats BEGIN
 INSERT INTO chat_nav(chat,owner,recent,tie) VALUES(new.id,new.owner,-coalesce(new.updated,0),-new.rowid);
 END;
CREATE TRIGGER IF NOT EXISTS nav_changed AFTER UPDATE OF owner,title,head,updated ON chats BEGIN
 UPDATE chat_nav SET owner=new.owner,recent=-coalesce(new.updated,0) WHERE chat=new.id;
 END;
CREATE TRIGGER IF NOT EXISTS nav_delete AFTER DELETE ON chats BEGIN
 DELETE FROM chat_nav WHERE chat=old.id;
 END;
CREATE TRIGGER IF NOT EXISTS nav_trash AFTER INSERT ON chat_trash BEGIN
 UPDATE chat_nav SET recent=recent WHERE chat=new.chat; END;
CREATE TRIGGER IF NOT EXISTS nav_restore AFTER DELETE ON chat_trash BEGIN
 UPDATE chat_nav SET recent=recent WHERE chat=old.chat; END;
CREATE INDEX IF NOT EXISTS chat_head_lookup ON chats(head);
CREATE TRIGGER IF NOT EXISTS nav_status AFTER UPDATE OF status ON turns WHEN new.status IS NOT old.status BEGIN
 UPDATE chat_nav SET recent=recent WHERE chat IN (SELECT id FROM chats WHERE head=new.id); END;
CREATE TRIGGER IF NOT EXISTS nav_tick_insert AFTER insert ON chat_nav BEGIN
 INSERT INTO nav_revision VALUES(new.owner,1) ON CONFLICT(owner) DO UPDATE SET n=n+1;
 END;
CREATE TRIGGER IF NOT EXISTS nav_tick_update AFTER update ON chat_nav BEGIN
 INSERT INTO nav_revision VALUES(new.owner,1) ON CONFLICT(owner) DO UPDATE SET n=n+1;
 END;
CREATE TRIGGER IF NOT EXISTS nav_tick_delete AFTER delete ON chat_nav BEGIN
 INSERT INTO nav_revision VALUES(old.owner,1) ON CONFLICT(owner) DO UPDATE SET n=n+1;
 END;
CREATE TRIGGER IF NOT EXISTS nav_departed AFTER UPDATE OF owner ON chat_nav WHEN old.owner<>new.owner BEGIN
 INSERT INTO nav_revision VALUES(old.owner,1) ON CONFLICT(owner) DO UPDATE SET n=n+1;
 END;
"""


def _legacy_studio(receipts):
    try:
        data = json.loads(receipts)
    except (TypeError, ValueError):
        return False
    return isinstance(data, list) and any(
        isinstance(method, dict) and method.get("kind") == "studio"
        for receipt in data if isinstance(receipt, dict)
        for method in (receipt.get("writingSkill"), receipt.get("requestedWriting"))
    )


def initialize(db):
    db.executescript(SCHEMA)
    db.execute("BEGIN IMMEDIATE")
    if not db.execute("SELECT 1 FROM settings WHERE name='navigation.v1'").fetchone():
        db.execute("""INSERT OR IGNORE INTO chat_nav(chat,owner,recent,tie)
            SELECT id,owner,-coalesce(updated,0),-rowid FROM chats""")
        db.execute("INSERT INTO settings VALUES('navigation.v1','1')")
    if not db.execute("SELECT 1 FROM settings WHERE name='navigation.studio.v1'").fetchone():
        # Older studio runs already have immutable server-issued receipts.
        # Never infer a studio run from a title, question or assistant text.
        # Keep mixed conversations listed by their ordinary head. Exclude only
        # the original studio turn from future personalization.
        for tid, receipts, cid in db.execute("""
                SELECT t.id,t.receipts,c.id FROM turns t
                LEFT JOIN chats c ON c.head=t.id AND c.owner=t.owner
                WHERE t.parent IS NULL AND instr(t.receipts,'"studio"')>0"""):
            if _legacy_studio(receipts):
                db.execute("INSERT OR IGNORE INTO settings VALUES(?,?)", ("studio.turn." + tid, cid or ""))
        db.execute("INSERT INTO settings VALUES('navigation.studio.v1','1')")
