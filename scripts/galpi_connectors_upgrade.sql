-- Run as the member schema owner after backup, before starting the new web build.
-- psql -X -w -v ON_ERROR_STOP=1 -v web_role=galpi_web -c 'SET search_path TO galpi_work01,pg_temp' -f scripts/galpi_connectors_upgrade.sql
-- Use the actual member schema and web role. Separate runtime roles also need:
-- GRANT USAGE ON SCHEMA galpi_work01 TO galpi_web;
-- GRANT SELECT, INSERT, UPDATE, DELETE ON galpi_work01.galpi_connector_logins, galpi_work01.galpi_oauth TO galpi_web;
-- GRANT SELECT, INSERT, UPDATE, DELETE ON galpi_work01.galpi_connectors TO galpi_web;
-- GRANT SELECT, INSERT, UPDATE, DELETE ON galpi_work01.galpi_connector_results TO galpi_web;
-- GRANT SELECT, INSERT, UPDATE, DELETE ON galpi_work01.galpi_connector_metrics TO galpi_web;
-- GRANT SELECT, INSERT ON galpi_work01.galpi_connector_history, galpi_work01.galpi_connector_citations TO galpi_web;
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
-- Share the exact DDL with fresh installs, including the transient preview table.
\if :{?flat_bundle}
\ir connectors.sql
\else
\ir ../galpi/connectors.sql
\endif
-- Optional for a separate, existing web role. Grant only the new table.
\if :{?web_role}
SELECT current_schema() AS member_schema \gset
GRANT SELECT, INSERT, UPDATE, DELETE ON :"member_schema".galpi_connector_metrics TO :"web_role";
\endif
COMMIT;
