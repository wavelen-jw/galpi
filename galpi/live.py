"""On-demand, read-only Galpi sources. No crawling, synchronization or vector index."""
import asyncio
import json

import httpx

from galpi.backend.mcp import read_tool
from .skills import KEY, Record


class LiveSource:
    """A host-wired JSON API or MCP endpoint with search and exact read operations.

    A source returns {"records": [{key,title,body,version,updated}, ...]}.
    Returned search passages need no second HTTP call until a read or a citation.
    """
    on_demand = True

    def __init__(self, *, name, description, owner, workspace, destination, endpoint,
                 mcp_tools=None, headers=None, transport=None, network=None):
        url = httpx.URL(endpoint)
        if (not owner or not destination or not url.host or url.scheme not in ("http", "https")
                or url.userinfo or url.fragment):
            raise ValueError("invalid_live_binding")
        if mcp_tools is not None and (set(mcp_tools) != {"search", "read"}
                or not all(isinstance(v, str) and v for v in mcp_tools.values())):
            raise ValueError("invalid_live_methods")
        self.name = name
        self.description = description
        self._scope = owner, workspace, destination
        self._url = url
        self._tools = dict(mcp_tools or {})
        # Bind derivative references to this connection, never to its secret.
        from galpi.backend.store import digest, dump
        binding = [owner,workspace,name,str(url),sorted(self._tools.items())]
        if network is None and transport is None:
            from .connector_config import Configuration
            network = Configuration().network
        self._network = network
        self._endpoint = endpoint
        if network and (route := network.fingerprint(endpoint)):
            binding.append(route)
        self.connection_id = digest(dump(binding).encode())
        self._headers = dict(headers or {})
        self._transport = transport

    def bind_network(self, policy):
        """File bindings use the site's reachability state without changing grants."""
        if self._network is None:
            return None
        if policy.fingerprint(self._endpoint) != self._network.fingerprint(self._endpoint):
            raise ValueError("invalid_live_source_configuration")
        self._network = policy
        return self._endpoint

    def enabled(self, scope):
        owner,workspace,target=self._scope
        grants=target if isinstance(target,frozenset) else (target,)
        return owner==scope.owner and workspace==scope.workspace and scope.destination in grants

    def _fetch(self, scope, operation, arguments):
        if not self.enabled(scope):
            raise PermissionError("unavailable_source")
        try:
            transport = self._network.transport(self._endpoint) if self._network else self._transport
            if self._tools:
                result = asyncio.run(read_tool(self._url, self._tools[operation], arguments,
                                               auth_headers=self._headers, transport=transport))
                if not isinstance(result, dict) or result.get("isError"):
                    raise ValueError
                data = result.get("structuredContent")
                if data is None:
                    part, = result["content"]
                    if part["type"] != "text":
                        raise ValueError
                    data = json.loads(part["text"])
            else:
                with httpx.Client(transport=transport, headers=self._headers, timeout=12,
                                  follow_redirects=False, trust_env=False) as api:
                    with api.stream("POST", self._url, json={"operation": operation, **arguments}) as res:
                        res.raise_for_status()
                        buf = bytearray()
                        for chunk in res.iter_bytes():
                            buf.extend(chunk)
                            if len(buf) > 1_500_000:
                                raise ValueError
                data = json.loads(buf)
            rows = data["records"]
            if not isinstance(rows, list):
                raise ValueError
            return [Record(r["key"], scope.owner, scope.workspace, r["title"], r["version"],
                           r["body"], r["updated"]) for r in rows]
        except (KeyError, AttributeError, TypeError, OSError, RuntimeError, ValueError, httpx.HTTPError):
            raise ValueError("live_source_unavailable") from None

    def search(self, scope, query):
        return self._fetch(scope, "search", {"query": query})

    def read(self, scope, key):
        if not KEY.fullmatch(key):
            raise ValueError("invalid_record_key")
        rows = self._fetch(scope, "read", {"key": key})
        return rows[0] if len(rows) == 1 and rows[0].key == key else None

    def related(self, scope, key):
        return ()


def configured(models, *, transport=None):
    """Read only server-owned bindings. Never discover endpoints from user input."""
    import os
    from pathlib import Path
    import re
    from . import shared
    from .skills import registered
    filename=os.environ.get("GALPI_LIVE_SOURCES_FILE")
    if not filename:
        return ()
    from .connector_config import Configuration
    configuration = Configuration()
    if not configuration.has_file:
        return ()
    network = configuration.network
    try:
        rows=json.loads(Path(filename).read_bytes())
        if not isinstance(rows, list):
            raise ValueError
        readers=[]
        for row in rows:
            if not isinstance(row,dict) or set(row)-{
                    "account","name","description","endpoint","models","workspace","mcp_tools","bearer_file"}:
                raise ValueError
            uid=row["account"]
            enabled=row["models"]
            workspace=row.get("workspace","")
            if (not re.fullmatch("[0-9a-f]{32}",uid) or not isinstance(workspace,str)
                    or not isinstance(enabled,list) or not enabled
                    or not set(enabled)<=set(shared.PAIR)&set(models.allowed)):
                raise ValueError
            url=httpx.URL(row["endpoint"])
            if (url.query or url.userinfo or url.fragment or
                   (url.scheme!="https" and url.host not in {"127.0.0.1","::1","localhost"})):
                raise ValueError
            if configuration.omit_public(row["endpoint"]):
                continue
            headers={}
            if "bearer_file" in row:
                path=Path(row["bearer_file"])
                if not path.is_absolute() or path.stat().st_mode & 0o077:
                    raise ValueError
                bearer=path.read_text().strip()
                if not bearer or not bearer.isascii() or any(c.isspace() for c in bearer):
                    raise ValueError
                headers={"Authorization":"Bearer "+bearer}
            destinations={models.allowed[k].key.rsplit("/",1)[0] for k in enabled}
            readers.append(LiveSource(name=row["name"],description=row["description"],
                            owner=shared.library(uid,enabled[0]),workspace=workspace,
                            destination=frozenset(destinations),endpoint=row["endpoint"],headers=headers,network=network,
                            mcp_tools=row.get("mcp_tools"),transport=transport))
        return registered(readers)
    except (TypeError,ValueError,KeyError,AttributeError,OSError,httpx.InvalidURL):
        raise ValueError("invalid_live_source_configuration") from None
