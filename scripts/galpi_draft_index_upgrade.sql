-- Existing installations only. Set search_path to the Galpi schema first.
-- Run outside a transaction as the schema owner.
CREATE INDEX CONCURRENTLY IF NOT EXISTS galpi_unsaved
    ON galpi_desk(owner,touched DESC) WHERE head IS NOT NULL;
