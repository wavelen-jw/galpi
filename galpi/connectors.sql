-- Apply inside the member schema. No passwords or authorization headers here.
CREATE TABLE IF NOT EXISTS galpi_connectors (
    id text PRIMARY KEY, config text NOT NULL
);
CREATE UNLOGGED TABLE IF NOT EXISTS galpi_connector_results (
    token text PRIMARY KEY, connector text NOT NULL, revision bigint NOT NULL,
    owner text NOT NULL, workspace text NOT NULL, model text NOT NULL,
    epoch bigint NOT NULL, expires bigint NOT NULL, payload text NOT NULL
);
CREATE INDEX IF NOT EXISTS connector_expiry ON galpi_connector_results(expires);
CREATE INDEX IF NOT EXISTS connector_owner ON galpi_connector_results(owner, expires);
CREATE TABLE IF NOT EXISTS galpi_connector_citations (
    turn text PRIMARY KEY REFERENCES turns(id) ON DELETE CASCADE,
    connector text NOT NULL, revision bigint NOT NULL, payload text NOT NULL
);

-- A temporary handle points at the private file store. No credentials in PG.
CREATE TABLE IF NOT EXISTS galpi_connector_logins (
    connector text NOT NULL REFERENCES galpi_connectors(id) ON DELETE CASCADE,
    account text NOT NULL REFERENCES galpi_accounts(workspace) ON DELETE CASCADE,
    org text NOT NULL, revision bigint NOT NULL, expires bigint NOT NULL,
    handle text NOT NULL UNIQUE, grant_id bigint NOT NULL UNIQUE,
    PRIMARY KEY(connector,account)
);
CREATE INDEX IF NOT EXISTS connector_login_expiry ON galpi_connector_logins(expires);

-- A crash or restore requires fresh consent. This table also holds single-use
-- state and callback receipts, never plaintext authorization codes or tokens.
CREATE UNLOGGED TABLE IF NOT EXISTS galpi_oauth (
    id text PRIMARY KEY, account text NOT NULL, connector text NOT NULL,
    expires bigint NOT NULL, checked_until bigint NOT NULL DEFAULT 0,
    busy_until bigint NOT NULL DEFAULT 0, sealed text NOT NULL
);
CREATE INDEX IF NOT EXISTS oauth_owner ON galpi_oauth(account,connector);
CREATE INDEX IF NOT EXISTS oauth_expiry ON galpi_oauth(expires);

-- Replaced office settings only. Public trust anchors, never private keys or grants.
CREATE TABLE IF NOT EXISTS galpi_connector_history (
    connector text NOT NULL REFERENCES galpi_connectors(id) ON DELETE CASCADE,
    org text NOT NULL, revision bigint NOT NULL, changed bigint NOT NULL,
    config text NOT NULL, route text NOT NULL, PRIMARY KEY(connector, org, revision)
);

CREATE UNLOGGED TABLE IF NOT EXISTS galpi_connector_metrics (
    org text NOT NULL, source text NOT NULL, hour bigint NOT NULL,
    outcome text NOT NULL, calls bigint NOT NULL, duration bigint NOT NULL,
    PRIMARY KEY(org,source,hour,outcome)
);
CREATE INDEX IF NOT EXISTS connector_metrics_hour ON galpi_connector_metrics(hour);
