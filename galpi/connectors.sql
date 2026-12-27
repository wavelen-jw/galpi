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
