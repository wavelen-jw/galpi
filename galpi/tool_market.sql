-- One publication per source. Payloads, secrets, prompts and attachments stay in
-- the authoritative skill, versioned app or connector stores.
CREATE TABLE IF NOT EXISTS galpi_market (
    kind text NOT NULL CONSTRAINT galpi_market_tool_kind_check CHECK(kind IN ('skill','plugin','connector','bundle')),
    source text NOT NULL,
    owner text NOT NULL REFERENCES galpi_accounts(workspace) ON DELETE CASCADE,
    version text NOT NULL,
    revision bigint NOT NULL,
    status text NOT NULL CHECK(status IN ('public','pending','rejected','stopped')),
    scope text NOT NULL CHECK(scope IN ('org','all')),
    org text NOT NULL CHECK((scope='all')=(org='')),
    field text NOT NULL,
    tags text[] NOT NULL,
    example text NOT NULL,
    assets text[] NOT NULL DEFAULT '{}',
    created bigint NOT NULL,
    recommended boolean NOT NULL DEFAULT false,
    PRIMARY KEY(kind,source)
);
CREATE INDEX IF NOT EXISTS galpi_market_status ON galpi_market(status,kind,org);

-- A bundle stores ordered references only. Its audience cannot grant access
-- to a child tool. Removing a child must leave all other references intact.
CREATE TABLE IF NOT EXISTS galpi_market_bundles (
    id text PRIMARY KEY,
    owner text NOT NULL REFERENCES galpi_accounts(workspace) ON DELETE CASCADE,
    name text NOT NULL CHECK(length(name) BETWEEN 1 AND 80),
    description text NOT NULL CHECK(length(description) BETWEEN 1 AND 2000),
    members jsonb NOT NULL CHECK(jsonb_array_length(members) BETWEEN 1 AND 100),
    version bigint NOT NULL DEFAULT 1,
    recipients text[] NOT NULL DEFAULT '{}',
    organizations text[] NOT NULL DEFAULT '{}',
    share_revision bigint NOT NULL DEFAULT 0
);
ALTER TABLE galpi_market_bundles ADD COLUMN IF NOT EXISTS questions text[] NOT NULL DEFAULT '{}'
    CHECK (cardinality(questions)<=5);

-- The editable bundle stays private or directly shared. Preserve the exact
-- submitted text and ordered references separately from any later edits.
ALTER TABLE galpi_market ADD COLUMN IF NOT EXISTS bundle_edition jsonb
    CHECK (bundle_edition IS NULL OR (
        kind='bundle' AND jsonb_array_length(bundle_edition->'members') BETWEEN 1 AND 100
        AND jsonb_array_length(bundle_edition->'questions')<=5
    ) IS TRUE);
ALTER TABLE galpi_market ADD COLUMN IF NOT EXISTS bundle_review jsonb
    CHECK (bundle_review IS NULL OR (
        kind='bundle' AND status='public' AND bundle_edition IS NOT NULL
        AND bundle_review->>'status' IN ('pending','rejected')
        AND bundle_review->>'version' ~ '^[1-9][0-9]*$'
        AND bundle_review->>'scope' IN ('org','all')
        AND ((bundle_review->>'scope'='all')=(bundle_review->>'org'=''))
        AND jsonb_array_length(bundle_review->'edition'->'members') BETWEEN 1 AND 100
        AND jsonb_array_length(bundle_review->'edition'->'questions')<=5
    ) IS TRUE);

-- Only a live app can have a second, unapproved submission. Access checks
-- continue to read the ordinary typed publication columns exclusively.
ALTER TABLE galpi_market ADD COLUMN IF NOT EXISTS plugin_review jsonb
    CHECK (plugin_review IS NULL OR (
        kind='plugin' AND status='public'
        AND (plugin_review->>'status' IN ('pending','rejected')
         AND plugin_review->>'version' ~ '^[1-9][0-9]*$'
         AND plugin_review->>'scope' IN ('org','all')
         AND ((plugin_review->>'scope'='all')=(plugin_review->>'org'=''))) IS TRUE
    ));

-- Only aggregate counters for a person/day. No query text or session contents.
CREATE TABLE IF NOT EXISTS galpi_market_activity (
    kind text NOT NULL, source text NOT NULL,
    account text NOT NULL REFERENCES galpi_accounts(workspace) ON DELETE CASCADE,
    day integer NOT NULL, uses bigint NOT NULL,
    PRIMARY KEY(kind,source,account,day)
);
CREATE INDEX IF NOT EXISTS galpi_market_day ON galpi_market_activity(day);

-- A bookmark references a tool, never an authorization or a copy of the tool.
CREATE TABLE IF NOT EXISTS galpi_market_pins (
    account text NOT NULL REFERENCES galpi_accounts(workspace) ON DELETE CASCADE,
    kind text NOT NULL, source text NOT NULL,
    PRIMARY KEY (account,kind,source)
);
CREATE TABLE IF NOT EXISTS galpi_market_reports (
    id text PRIMARY KEY,
    kind text NOT NULL, source text NOT NULL, version text NOT NULL,
    reporter text REFERENCES galpi_accounts(workspace) ON DELETE SET NULL,
    reason text NOT NULL CHECK(length(reason) BETWEEN 1 AND 500),
    created bigint NOT NULL,
    resolved bigint,
    moderator text REFERENCES galpi_accounts(workspace) ON DELETE SET NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS galpi_market_open_report
    ON galpi_market_reports(kind,source,version,reporter) WHERE resolved IS NULL;

-- Independent of publication, installations and personal storage. A release
-- stays invalidated across an unblock, even on a different web worker.
CREATE TABLE IF NOT EXISTS galpi_market_blocks (
    plugin text NOT NULL, version bigint NOT NULL CHECK(version>0),
    active boolean NOT NULL, revision bigint NOT NULL CHECK(revision>0),
    reason text NOT NULL CHECK(length(reason) BETWEEN 1 AND 500),
    PRIMARY KEY(plugin,version)
);

-- Append only for the web role. Never store questions, files or recipient lists.
CREATE TABLE IF NOT EXISTS galpi_market_events (
    id text PRIMARY KEY DEFAULT gen_random_uuid()::text,
    created bigint NOT NULL, actor text NOT NULL, action text NOT NULL,
    kind text NOT NULL, source text NOT NULL, version text NOT NULL, revision bigint NOT NULL,
    name text NOT NULL, scope text NOT NULL, reason text NOT NULL CHECK(length(reason)<=500)
);
CREATE INDEX IF NOT EXISTS galpi_market_recent_events ON galpi_market_events(created DESC,id);

-- Feedback is authored separately from the operator-only reason. An inbox
-- delivery points at an event, never at the full review or a user's work.
ALTER TABLE galpi_market ADD COLUMN IF NOT EXISTS feedback text NOT NULL DEFAULT ''
    CHECK(length(feedback)<=500);
ALTER TABLE galpi_market_events ADD COLUMN IF NOT EXISTS feedback text NOT NULL DEFAULT ''
    CHECK(length(feedback)<=500);
CREATE TABLE IF NOT EXISTS galpi_market_inbox (
    account text NOT NULL REFERENCES galpi_accounts(workspace) ON DELETE CASCADE,
    event text NOT NULL REFERENCES galpi_market_events(id) ON DELETE CASCADE,
    seen boolean NOT NULL DEFAULT false,
    PRIMARY KEY(account,event)
);
-- Update notices are derived from current offers. A read receipt is never
-- a grant and only the most recent acknowledgment per account/tool is kept.
CREATE TABLE IF NOT EXISTS galpi_market_update_reads (
    account text NOT NULL REFERENCES galpi_accounts(workspace) ON DELETE CASCADE,
    kind text NOT NULL, source text NOT NULL, version text NOT NULL,
    PRIMARY KEY(account,kind,source)
);

-- Delegation expires on a change of organisation. No delegated account is
-- ever an operations administrator or a connector credential administrator.
CREATE TABLE IF NOT EXISTS galpi_market_delegates (
    account text PRIMARY KEY REFERENCES galpi_accounts(workspace) ON DELETE CASCADE,
    org text NOT NULL CHECK(org<>''),
    duty text NOT NULL CHECK(duty IN ('manager','reviewer'))
);
-- A new custodian may manage only the public package and their own updates.
-- Private historical bytes stay inaccessible, even through rollback.
CREATE TABLE IF NOT EXISTS galpi_market_custody (
    plugin text PRIMARY KEY REFERENCES galpi_plugins(id) ON DELETE CASCADE,
    release bigint NOT NULL, cutoff bigint NOT NULL CHECK(cutoff>=release)
);
CREATE TABLE IF NOT EXISTS galpi_market_transfers (
    event text PRIMARY KEY REFERENCES galpi_market_events(id),
    previous_owner text NOT NULL, successor text NOT NULL
);

-- Do not cascade-delete ongoing public service when retiring an account.
-- Suspension remains possible and a custodian can assume a live publication.
CREATE OR REPLACE FUNCTION protect_market_owner() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $guard$
BEGIN
    IF OLD.first_login IS NOT NULL AND EXISTS (
        SELECT 1 FROM galpi_market WHERE owner=OLD.workspace
        AND kind IN ('skill','plugin') AND status IN ('pending','public')
    ) THEN
        RAISE EXCEPTION 'market_handover_or_stop_required' USING ERRCODE='23503';
    END IF;
    RETURN OLD;
END $guard$;
CREATE OR REPLACE TRIGGER protect_market_owner
    BEFORE DELETE ON galpi_accounts FOR EACH ROW EXECUTE FUNCTION protect_market_owner();
