-- Development/evaluation only. Apply in a dedicated, persistent Galpi budget schema.
-- Do not discard outstanding reservations or reset a previously lowered ceiling.
BEGIN;
SET LOCAL lock_timeout = '5s';
DO $scope$
BEGIN
    IF current_schema() IS NULL OR current_schema() !~ '^galpi_[a-z0-9_]{1,48}$' THEN
        RAISE EXCEPTION 'galpi_schema_required';
    END IF;
    PERFORM set_config('search_path', format('%I,pg_temp', current_schema()), true);
    IF NOT EXISTS (SELECT 1 FROM _galpi_primary WHERE version=1) THEN
        RAISE EXCEPTION 'galpi_primary_required';
    END IF;
END $scope$;
CREATE TABLE IF NOT EXISTS galpi_solar_ceiling (
    id integer PRIMARY KEY CHECK (id=1),
    micro_usd bigint NOT NULL CHECK (micro_usd BETWEEN 0 AND 15000000)
);
CREATE TABLE IF NOT EXISTS galpi_solar_spend (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    micro_usd bigint NOT NULL CHECK (micro_usd>=0),
    measured boolean NOT NULL DEFAULT false
);
COMMIT;
