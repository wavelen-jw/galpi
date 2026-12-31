-- Run as the member schema owner after backup, before starting the new web build.
-- psql -X -w -v ON_ERROR_STOP=1 -c 'SET search_path TO galpi_work01,pg_temp' -f scripts/galpi_plugins_upgrade.sql
-- Use the actual member schema and web role. Separate runtime roles also need:
-- GRANT USAGE ON SCHEMA galpi_work01 TO galpi_web;
-- GRANT SELECT, INSERT, UPDATE, DELETE ON galpi_work01.galpi_plugins, galpi_work01.galpi_plugin_installs, galpi_work01.galpi_plugin_data TO galpi_web;
-- GRANT SELECT, INSERT, UPDATE, DELETE ON galpi_work01.galpi_plugin_work TO galpi_web;
-- GRANT SELECT, INSERT ON galpi_work01.galpi_plugin_versions, galpi_work01.galpi_plugin_history TO galpi_web;
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';
DO $scope$
DECLARE
    target text := current_schema();
BEGIN
    IF target IS NULL OR target !~ '^galpi_[a-z0-9_]{1,48}$' THEN
        RAISE EXCEPTION 'galpi_schema_required';
    END IF;
    PERFORM set_config('search_path', format('%I,pg_temp', target), true);
    IF to_regclass(format('%I._galpi_primary', target)) IS NULL
       OR to_regclass(format('%I.galpi_accounts', target)) IS NULL
       OR to_regclass(format('%I.turns', target)) IS NULL THEN
        RAISE EXCEPTION 'galpi_primary_required';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM _galpi_primary WHERE version=1) THEN
        RAISE EXCEPTION 'galpi_primary_required';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(target,0));
END $scope$;
ALTER TABLE IF EXISTS galpi_plugin_versions ADD COLUMN IF NOT EXISTS notes text NOT NULL DEFAULT '';
ALTER TABLE IF EXISTS galpi_plugin_versions ADD COLUMN IF NOT EXISTS short text NOT NULL DEFAULT '';
ALTER TABLE IF EXISTS galpi_plugin_installs ADD COLUMN IF NOT EXISTS grant_key text NOT NULL DEFAULT gen_random_uuid()::text;
ALTER TABLE IF EXISTS galpi_plugin_installs ADD COLUMN IF NOT EXISTS data_key text NOT NULL DEFAULT gen_random_uuid()::text;
-- Also installs the account-owned work table. Tab-only drafts are private to
-- the browser until their owner chooses to save them.
\ir ../galpi/plugins.sql

-- Give each previously unnamed snapshot a visible title. Keep its immutable
-- ID, contents, revision and original installation/login boundary intact.
ALTER TABLE galpi_plugin_work ADD COLUMN IF NOT EXISTS title text NOT NULL
    DEFAULT '기존 작업' CHECK (length(title) BETWEEN 1 AND 80);
DO $named_work$
BEGIN
    IF to_regclass('galpi_plugin_work_title_key') IS NULL THEN
        ALTER TABLE galpi_plugin_work
            DROP CONSTRAINT galpi_plugin_work_account_plugin_work_key_version_scope_key,
            ADD CONSTRAINT galpi_plugin_work_title_key UNIQUE(account,plugin,work_key,version,scope,title);
    END IF;
END $named_work$;

-- A pre-upgrade tab used the unprefixed grant for its local work namespace.
-- Seed it once, never reset it to the latest run grant on subsequent upgrades.
ALTER TABLE galpi_plugin_installs ADD COLUMN IF NOT EXISTS work_key text;
UPDATE galpi_plugin_installs SET work_key=replace(grant_key,'market.','') WHERE work_key IS NULL;
ALTER TABLE galpi_plugin_installs
    ALTER COLUMN work_key SET DEFAULT gen_random_uuid()::text,
    ALTER COLUMN work_key SET NOT NULL;

-- Previous releases tied values to an installation with ON DELETE CASCADE.
-- Backfill in the same transaction as the key change, before accepting writes.
DO $retain$
BEGIN
    IF to_regclass('galpi_plugin_data_set_pkey') IS NULL THEN
        ALTER TABLE galpi_plugin_data
            ADD COLUMN data_key text, ADD COLUMN app_name text, ADD COLUMN updated bigint;
        UPDATE galpi_plugin_data d SET data_key=i.data_key, app_name=v.name,
            updated=(extract(epoch FROM transaction_timestamp()) * 1000000)::bigint
        FROM galpi_plugin_installs i JOIN galpi_plugin_versions v
          ON v.plugin=i.plugin AND v.version=i.version
        WHERE d.account=i.account AND d.plugin=i.plugin;
        ALTER TABLE galpi_plugin_data
            ALTER COLUMN data_key SET NOT NULL, ALTER COLUMN app_name SET NOT NULL,
            ALTER COLUMN updated SET NOT NULL,
            DROP CONSTRAINT galpi_plugin_data_account_plugin_fkey,
            DROP CONSTRAINT galpi_plugin_data_pkey,
            ADD FOREIGN KEY(account) REFERENCES galpi_accounts(workspace) ON DELETE CASCADE,
            ADD CONSTRAINT galpi_plugin_data_set_pkey PRIMARY KEY(account,plugin,data_key,name);
    END IF;
END $retain$;
INSERT INTO galpi_plugin_history(account, plugin, version)
    SELECT account, plugin, version FROM galpi_plugin_installs ON CONFLICT DO NOTHING;
ALTER TABLE galpi_plugin_work
    DROP CONSTRAINT IF EXISTS galpi_plugin_work_payload_check,
    ADD CONSTRAINT galpi_plugin_work_payload_check CHECK (octet_length(payload) <= 262144);
COMMIT;
