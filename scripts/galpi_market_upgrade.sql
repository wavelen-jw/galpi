-- Run as the member schema owner after backup, before starting the new web build.
-- Re-run for existing markets to install publication review, secondary fields and bundle questions.
-- Pending requests and previously stopped publications keep their status.
-- psql -X -w -v ON_ERROR_STOP=1 -c 'SET search_path TO galpi_work01,pg_temp' -f scripts/galpi_market_upgrade.sql
-- Use the actual member schema and web role. Separate runtime roles also need:
-- GRANT USAGE ON SCHEMA galpi_work01 TO galpi_web;
-- GRANT SELECT, INSERT ON galpi_work01.galpi_market_transfers TO galpi_web;
-- GRANT SELECT, INSERT, UPDATE, DELETE ON galpi_work01.galpi_market_delegates, galpi_work01.galpi_market_custody TO galpi_web;
-- GRANT UPDATE ON galpi_work01.galpi_market_skills, galpi_work01.galpi_market_skill_assets TO galpi_web;
-- GRANT SELECT, INSERT, UPDATE, DELETE ON galpi_work01.galpi_market,
--   galpi_work01.galpi_market_bundles,
--   galpi_work01.galpi_market_activity, galpi_work01.galpi_market_reports, galpi_work01.galpi_market_pins TO galpi_web;
-- GRANT SELECT, INSERT, UPDATE ON galpi_work01.galpi_market_blocks TO galpi_web;
-- GRANT SELECT, INSERT ON galpi_work01.galpi_market_events TO galpi_web;
-- GRANT SELECT, INSERT, UPDATE ON galpi_work01.galpi_market_inbox,
--   galpi_work01.galpi_market_update_reads TO galpi_web;
-- GRANT SELECT, INSERT, DELETE ON galpi_work01.galpi_market_skills,
--   galpi_work01.galpi_market_skill_assets TO galpi_web;
-- GRANT SELECT, INSERT, DELETE ON galpi_work01.galpi_skill_forms TO galpi_web;
-- GRANT SELECT ON galpi_work01.galpi_market_skill_files TO galpi_web;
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
\ir ../galpi/tool_market.sql
\ir ../galpi/market_skill_editions.sql
DO $verify$
BEGIN
    -- 4-2 accepted three kinds. Replace just that constraint under the
    -- existing schema lock, retaining all publications and review states.
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='galpi_market'::regclass
                   AND conname='galpi_market_tool_kind_check') THEN
        ALTER TABLE galpi_market DROP CONSTRAINT galpi_market_kind_check,
            ADD CONSTRAINT galpi_market_tool_kind_check CHECK(kind IN ('skill','plugin','connector','bundle'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_attribute
          WHERE attrelid='galpi_market'::regclass AND attname='plugin_review'
            AND atttypid='jsonb'::regtype AND NOT attisdropped AND NOT attnotnull) THEN
        RAISE EXCEPTION 'galpi_market_review_column_required';
    END IF;
    IF (SELECT count(*) FROM pg_attribute WHERE attrelid='galpi_market'::regclass
          AND attname IN ('bundle_edition','bundle_review') AND atttypid='jsonb'::regtype
          AND NOT attisdropped AND NOT attnotnull)<>2 THEN
        RAISE EXCEPTION 'galpi_market_bundle_columns_required';
    END IF;
END $verify$;
-- A revised, private copy is never evidence of an earlier submission.
-- Capture only the exact edition still available from a 4-3 installation.
UPDATE galpi_market m SET bundle_edition=jsonb_build_object('name',b.name,'description',b.description,
        'members',b.members,'questions',b.questions)
    FROM galpi_market_bundles b WHERE m.kind='bundle' AND m.bundle_edition IS NULL
    AND b.id=m.source AND b.owner=m.owner AND b.version::text=m.version;
COMMIT;
