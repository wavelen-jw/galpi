-- Shared executable artifacts are immutable. Installation and consent belong
-- to the viewer, independently of both the author and other recipients.
CREATE TABLE IF NOT EXISTS galpi_plugins (
    id text PRIMARY KEY,
    owner text NOT NULL REFERENCES galpi_accounts(workspace) ON DELETE CASCADE,
    latest bigint NOT NULL CHECK (latest > 0),
    recipients text[] NOT NULL DEFAULT '{}',
    organizations text[] NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS galpi_plugin_owner ON galpi_plugins(owner);
CREATE TABLE IF NOT EXISTS galpi_plugin_versions (
    plugin text NOT NULL REFERENCES galpi_plugins(id) ON DELETE CASCADE,
    version bigint NOT NULL CHECK (version > 0),
    name text NOT NULL,
    description text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('html','zip','url')),
    permissions text[] NOT NULL,
    address text NOT NULL,
    content bytea NOT NULL,
    created bigint NOT NULL,
    PRIMARY KEY(plugin, version)
);
CREATE TABLE IF NOT EXISTS galpi_plugin_installs (
    account text NOT NULL REFERENCES galpi_accounts(workspace) ON DELETE CASCADE,
    plugin text NOT NULL,
    version bigint NOT NULL,
    permissions text[] NOT NULL,
    PRIMARY KEY(account, plugin),
    FOREIGN KEY(plugin,version) REFERENCES galpi_plugin_versions(plugin,version) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS galpi_plugin_installed ON galpi_plugin_installs(plugin,version);
