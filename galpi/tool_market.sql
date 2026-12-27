-- One decision per source. Payloads, secrets, prompts and attachments stay in
-- the authoritative skill, versioned app or connector stores.
CREATE TABLE IF NOT EXISTS galpi_market (
    kind text NOT NULL CHECK(kind IN ('skill','plugin','connector')),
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

-- Only aggregate counters for a person/day. No query text or session contents.
CREATE TABLE IF NOT EXISTS galpi_market_activity (
    kind text NOT NULL, source text NOT NULL,
    account text NOT NULL REFERENCES galpi_accounts(workspace) ON DELETE CASCADE,
    day integer NOT NULL, uses bigint NOT NULL,
    PRIMARY KEY(kind,source,account,day)
);
CREATE INDEX IF NOT EXISTS galpi_market_day ON galpi_market_activity(day);
