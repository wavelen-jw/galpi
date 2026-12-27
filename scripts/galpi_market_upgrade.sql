-- Run as the member schema owner after backup, before starting the new web build.
-- Re-run for existing markets. This also installs galpi_market.plugin_review
-- without promoting pending submissions or recreating withdrawn installations.
-- psql -X -w -v ON_ERROR_STOP=1 -c 'SET search_path TO galpi_work01,pg_temp' -f scripts/galpi_market_upgrade.sql
-- Use the actual member schema and web role. Separate runtime roles also need:
-- GRANT USAGE ON SCHEMA galpi_work01 TO galpi_web;
-- GRANT SELECT, INSERT, UPDATE, DELETE ON galpi_work01.galpi_market,
--   galpi_work01.galpi_market_bundles,
--   galpi_work01.galpi_market_activity, galpi_work01.galpi_market_reports, galpi_work01.galpi_market_pins TO galpi_web;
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
END $verify$;
COMMIT;
