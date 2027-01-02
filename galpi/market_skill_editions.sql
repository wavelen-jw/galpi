-- A public release and its replacement may be under two different grants.
-- Never use the editable draft as a fallback for a mismatched historical pin.
ALTER TABLE galpi_market ADD COLUMN IF NOT EXISTS skill_review jsonb
    CHECK (skill_review IS NULL OR (
        kind='skill' AND status='public'
        AND skill_review->>'status' IN ('pending','rejected')
        AND skill_review->>'version' ~ '^[a-f0-9]{64}$'
        AND skill_review->>'scope' IN ('org','all')
        AND ((skill_review->>'scope'='all')=(skill_review->>'org'=''))
        AND jsonb_typeof(skill_review->'assets')='array'
    ) IS TRUE);

-- Append after skill_review for identical new and upgraded publication schemas.
ALTER TABLE galpi_market ADD COLUMN IF NOT EXISTS extra_fields text[] NOT NULL DEFAULT '{}';

CREATE TABLE IF NOT EXISTS galpi_market_skills (
    skill text NOT NULL REFERENCES galpi_writing_skills(id) ON DELETE CASCADE,
    version text NOT NULL,
    owner text NOT NULL REFERENCES galpi_accounts(workspace) ON DELETE CASCADE,
    title text NOT NULL, description text NOT NULL, prompt text NOT NULL,
    cost bigint NOT NULL, meta text, updated bigint NOT NULL,
    PRIMARY KEY(skill,version)
);

-- The positions, names and purposes belong to the submitted edition. The
-- immutable source or copy remains shared and its permission is checked live.
CREATE TABLE IF NOT EXISTS galpi_market_skill_assets (
    skill text NOT NULL, version text NOT NULL, id text NOT NULL,
    position bigint NOT NULL, role text NOT NULL, name text NOT NULL,
    source text, material text, CHECK ((source IS NULL) <> (material IS NULL)),
    PRIMARY KEY(skill,version,id),
    FOREIGN KEY(skill,version) REFERENCES galpi_market_skills(skill,version) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS market_skill_material ON galpi_market_skill_assets(material);

CREATE OR REPLACE VIEW galpi_market_skill_files AS
 SELECT a.*,0 AS published,CASE WHEN
 (a.material IS NOT NULL AND EXISTS (SELECT 1 FROM galpi_skill_passages b WHERE b.material=a.material))
 OR (s.approved=1 AND s.status IN ('extracted','partial') AND s.owner='@account-'||e.owner)
 THEN 1 ELSE 0 END AS available
 FROM galpi_market_skill_assets a JOIN galpi_market_skills e USING (skill,version)
 LEFT JOIN sources s ON s.id=a.source;

-- Adopt only a publication still bound to its original editable revision.
-- Reapplying the migration never imports later private edits or attachments.
INSERT INTO galpi_market_skills(skill,version,owner,title,description,prompt,cost,meta,updated)
 SELECT p.id,p.pin,m.owner,p.title,p.description,p.prompt,p.cost,x.value,p.updated
 FROM galpi_market m JOIN galpi_writing_skills p ON p.id=m.source AND p.pin=m.version
    AND p.owner='@account-'||m.owner
 LEFT JOIN settings x ON x.name='galpi.skill.market.'||p.id
 WHERE m.kind='skill' AND m.status<>'stopped'
 ON CONFLICT DO NOTHING;
INSERT INTO galpi_market_skill_assets(skill,version,id,position,role,name,source,material)
 SELECT a.skill,m.version,a.id,a.position,a.role,a.name,a.source,a.material
 FROM galpi_market m JOIN galpi_writing_skills p ON p.id=m.source AND p.pin=m.version
    AND p.owner='@account-'||m.owner
 JOIN galpi_skill_assets a ON a.skill=p.id AND a.id=ANY(m.assets)
 WHERE m.kind='skill' AND m.status<>'stopped'
 ON CONFLICT DO NOTHING;

-- A private source is never an access path for recipients. One cleaned form
-- may be referenced by both the editable copy and multiple approved editions.
CREATE TABLE IF NOT EXISTS galpi_skill_forms (
    skill text NOT NULL REFERENCES galpi_writing_skills(id) ON DELETE CASCADE,
    id text NOT NULL, payload bytea NOT NULL, mapping text NOT NULL,
    PRIMARY KEY (skill, id)
);
