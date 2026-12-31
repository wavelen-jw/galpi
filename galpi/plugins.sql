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
    notes text NOT NULL DEFAULT '',
    kind text NOT NULL CHECK (kind IN ('html','zip','url')),
    permissions text[] NOT NULL,
    address text NOT NULL,
    content bytea NOT NULL,
    created bigint NOT NULL,
    short text NOT NULL DEFAULT '',
    PRIMARY KEY(plugin, version)
);
CREATE TABLE IF NOT EXISTS galpi_plugin_installs (
    account text NOT NULL REFERENCES galpi_accounts(workspace) ON DELETE CASCADE,
    plugin text NOT NULL,
    version bigint NOT NULL,
    permissions text[] NOT NULL,
    grant_key text NOT NULL DEFAULT gen_random_uuid()::text,
    -- Stable across edition changes, independent of the short-lived run grant.
    work_key text NOT NULL DEFAULT gen_random_uuid()::text,
    data_key text NOT NULL DEFAULT gen_random_uuid()::text,
    PRIMARY KEY(account, plugin),
    FOREIGN KEY(plugin,version) REFERENCES galpi_plugin_versions(plugin,version) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS galpi_plugin_installed ON galpi_plugin_installs(plugin,version);

-- A saved value belongs to its account even after the executable is removed.
-- A new installation has its own data_key until the owner reconnects a set.
CREATE TABLE IF NOT EXISTS galpi_plugin_data (
    account text NOT NULL REFERENCES galpi_accounts(workspace) ON DELETE CASCADE,
    plugin text NOT NULL,
    data_key text NOT NULL,
    app_name text NOT NULL,
    updated bigint NOT NULL,
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 128),
    payload text NOT NULL CHECK (octet_length(payload) <= 65536),
    CONSTRAINT galpi_plugin_data_set_pkey PRIMARY KEY(account,plugin,data_key,name)
);

-- A user's resumable work is managed by the host only. It survives removal
-- of the app, grant or creator, but never deletion of the user's account.
CREATE TABLE IF NOT EXISTS galpi_plugin_work (
    account text NOT NULL REFERENCES galpi_accounts(workspace) ON DELETE CASCADE,
    id text NOT NULL DEFAULT gen_random_uuid()::text,
    plugin text NOT NULL,
    work_key text NOT NULL,
    version bigint NOT NULL CHECK (version > 0),
    scope text NOT NULL,
    app_name text NOT NULL,
    title text NOT NULL DEFAULT '기존 작업' CHECK (length(title) BETWEEN 1 AND 80),
    updated bigint NOT NULL,
    revision text NOT NULL DEFAULT gen_random_uuid()::text,
    payload text NOT NULL CHECK (octet_length(payload) <= 262144),
    PRIMARY KEY(account,id),
    CONSTRAINT galpi_plugin_work_title_key UNIQUE(account,plugin,work_key,version,scope,title)
);

-- Only versions actually selected during this installation are available
-- for rollback. Sharing an app does not disclose the author's old releases.
CREATE TABLE IF NOT EXISTS galpi_plugin_history (
    account text NOT NULL,
    plugin text NOT NULL,
    version bigint NOT NULL,
    PRIMARY KEY(account,plugin,version),
    FOREIGN KEY(account,plugin) REFERENCES galpi_plugin_installs(account,plugin) ON DELETE CASCADE,
    FOREIGN KEY(plugin,version) REFERENCES galpi_plugin_versions(plugin,version) ON DELETE CASCADE
);
