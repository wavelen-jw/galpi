"""Submitted personal skills. Keep direct sharing on the editable copy."""
from ..connectors import Problem


def ready(db):
    return hasattr(db, "require_tables") and bool(db.execute("""SELECT 1 WHERE
        to_regclass('galpi_market') IS NOT NULL AND to_regclass('galpi_market_skill_files') IS NOT NULL""").fetchone())


def capture(db, uid, key, version, assets):
    # Bind to the exact editable revision in the same transaction as publication.
    source = db.execute("""SELECT p.id,p.pin,?,p.title,p.description,p.prompt,p.cost,x.value,p.updated
        FROM galpi_writing_skills p LEFT JOIN settings x ON x.name='galpi.skill.market.'||p.id
        WHERE p.id=? AND p.pin=? AND p.owner='@account-'||?""", (uid, key, version, uid)).fetchone()
    if not source:
        raise Problem("스킬 버전이 변경됐습니다. 다시 확인하세요.", 409)
    db.execute("""INSERT INTO galpi_market_skills(skill,version,owner,title,description,prompt,cost,meta,updated)
        VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""", tuple(source))
    db.execute("""INSERT INTO galpi_market_skill_assets(skill,version,id,position,role,name,source,material)
        SELECT skill,?,id,position,role,name,source,material FROM galpi_skill_files
        WHERE skill=? AND id=ANY(?::text[]) AND available=1 ON CONFLICT DO NOTHING""",
        (version, key, assets))
    if len(assets) != db.execute("""SELECT count(*) FROM galpi_market_skill_files
            WHERE skill=? AND version=? AND id=ANY(?::text[]) AND available=1""", (key, version, assets)).fetchone()[0]:
        raise Problem("스킬에 포함할 자료의 사용 권한을 다시 확인하세요.", 409)


def release(db, material):
    """A copied text may still be referenced by an independent copy or a publication."""
    if not material or db.execute(
            "SELECT 1 FROM galpi_skill_assets WHERE material=? LIMIT 1", (material,)).fetchone():
        return
    if ready(db) and db.execute(
            "SELECT 1 FROM galpi_market_skill_assets WHERE material=? LIMIT 1", (material,)).fetchone():
        return
    db.execute("DELETE FROM galpi_skill_vectors WHERE kind='material' AND item=?", (material,))
    db.execute("DELETE FROM galpi_skill_passages WHERE material=?", (material,))


def prune(db, key):
    """Retain only the live and review references. A repeated pin can have two grants."""
    removed = db.execute("""DELETE FROM galpi_market_skill_assets a WHERE skill=? AND NOT EXISTS (
            SELECT 1 FROM galpi_market m WHERE m.kind='skill' AND m.source=a.skill AND m.status<>'stopped'
              AND ((m.version=a.version AND a.id=ANY(m.assets))
                OR (m.skill_review->>'version'=a.version AND m.skill_review->'assets' @> jsonb_build_array(a.id))))
            RETURNING material""", (key,)).fetchall()
    db.execute("""DELETE FROM galpi_market_skills e WHERE skill=? AND NOT EXISTS (
        SELECT 1 FROM galpi_market m WHERE m.kind='skill' AND m.source=e.skill AND m.status<>'stopped'
        AND (m.version=e.version OR m.skill_review->>'version'=e.version))""", (key,))
    from ..onedit import skill_form
    skill_form.prune(db, key)
    for material in {a[0] for a in removed if a[0]}:
        release(db, material)


# A single query for all current submissions. Do not fetch prompts or bodies
# when listing the review queue. A subsequent inspection is tied to its revision.
_REQUESTS = """SELECT source,owner,coalesce(skill_review->>'version',version) AS version,
    CASE WHEN skill_review IS NOT NULL THEN ARRAY(SELECT jsonb_array_elements_text(skill_review->'assets'))
         ELSE assets END AS assets,version AS live_version FROM galpi_market WHERE kind='skill'"""


def submitted(db):
    skills = {r["skill"]: dict(r) for r in db.execute("WITH requests AS (" + _REQUESTS + """)
        SELECT s.skill,s.title,s.description,s.meta::jsonb->'sharedForm' AS shared_form,l.title AS live_name,ARRAY['작성 지침'] AS live_permissions
        FROM requests m JOIN galpi_market_skills s ON s.skill=m.source AND s.version=m.version AND s.owner=m.owner
        LEFT JOIN galpi_market_skills l ON l.skill=s.skill AND l.version=m.live_version AND l.owner=m.owner""")}
    attachments: dict[str, list] = {}
    for a in db.execute("WITH requests AS (" + _REQUESTS + """)
            SELECT f.skill,f.name,f.role,f.available FROM requests m JOIN galpi_market_skill_files f
              ON f.skill=m.source AND f.version=m.version AND f.id=ANY(m.assets)
            ORDER BY f.skill,f.position"""):
        attachments.setdefault(a["skill"], []).append(a)
    return skills, attachments


def read(db, key, version, *, live=False):
    requests = ("SELECT source,owner,version,assets FROM galpi_market WHERE kind='skill' AND status='public'"
                if live else _REQUESTS)
    row = db.execute("WITH requests AS (" + requests + """)
        SELECT e.*,m.assets FROM requests m JOIN galpi_market_skills e ON e.skill=m.source
        AND e.version=m.version AND e.owner=m.owner WHERE m.source=? AND m.version=?""", (key, version)).fetchone()
    if not row:
        return None, []
    assets = [dict(a) for a in db.execute("""SELECT * FROM galpi_market_skill_files
        WHERE skill=? AND version=? AND id=ANY(?::text[]) ORDER BY position""", (key, version, row["assets"]))]
    return dict(row), assets
