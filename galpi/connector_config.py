"""Server-owned API/MCP routes, declarations and built-in read-only sources."""
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import stat

from .backend.store import digest, dump
from .connector_network import NetworkPolicy
from .connector_operations import internet_endpoints, supported_template, template_options
from .plugin_service import parse_apps


# Entries from earlier installations may coexist with usable registrations.
# Skip these without loading credentials or probes. Other spelling errors are fatal.
_WITHDRAWN = ("briefing", "national-rnd", "evidence-v1", "evidence-v2", "evidence-api")


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _credential(directory, raw, config, *, track_replacement=False):
    if config["auth"] == "none":
        if "secret_file" in raw:
            raise ValueError
        return {}, None
    name = raw["secret_file"]
    if not isinstance(name, str) or not name.strip():
        raise ValueError
    path = directory / name
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_size > 4098:
            raise ValueError
        token = stream.read(4099).decode("ascii").removesuffix("\n").removesuffix("\r")
    if not re.fullmatch(r"[!-~]{1,4096}", token):
        raise ValueError
    headers = ({"Authorization": "Bearer " + token} if config["auth"] == "bearer"
               else {config["header"]: token})
    # Bind review to the provisioned file revision. No secret, secret digest or
    # path goes into the database. Read the next credential only at restart.
    if track_replacement:
        return headers, [name, info.st_mtime_ns, info.st_ctime_ns, info.st_ino]
    return headers, [name, info.st_mtime_ns]


@dataclass(frozen=True)
class Declaration:
    item: dict
    headers: dict = field(repr=False)
    query: str | dict | None = field(repr=False)


class Configuration:
    def __init__(self):
        self.resources = {}
        self.declarations: dict[str, Declaration] = {}
        self.skipped: set[str] = set()
        section = "file"
        try:
            data: dict
            filename = os.getenv("GALPI_CONNECTORS_FILE")
            self.has_file = filename is not None
            mode = os.getenv("GALPI_CONNECTORS_MODE","")
            if mode not in ("","closed"):
                raise ValueError
            closed = mode == "closed" or os.getenv("GALPI_AUTH_MODE") == "institution"
            if not self.has_file:
                self.directory = Path(".")
                data = {}
            else:
                path = Path(filename or "")
                if not path.is_absolute() or not path.is_file() or path.stat().st_mode & 0o022:
                    raise ValueError
                self.directory = path.parent
                data = json.loads(path.read_bytes(), object_pairs_hook=_unique)
            if not isinstance(data, dict) or data.keys() - {"allow_public", "routes", "connectors", "web_apps", "admin_profiles"}:
                raise ValueError
            section = "routes"
            self.implicit = "allow_public" not in data
            allow_public = data.get("allow_public", False)
            if closed and allow_public is not False:
                raise ValueError
            routes = data.get("routes", [])
            self.network = NetworkPolicy(routes, allow_public, self.directory)
            self.routes = [entry["endpoint"] for entry in routes]
            section = "web_apps"
            self.web_apps = parse_apps(data.get("web_apps", []), self.network)
            section = "connectors"
            entries = data.get("connectors", [])
            if not isinstance(entries, list):
                raise ValueError
            self.entries = entries
            # An explicit list (including []) or private routing always wins.
            self.internet_defaults = not closed and (not self.has_file or (
                allow_public and "connectors" not in data and not routes))
            self.runtime = self.network
            section = "admin_profiles"
            from .connector_control import profiles
            self.admin_profiles = profiles(self, data.get("admin_profiles", []))
            self.reserved = {p.public["endpoint"] for p in self.admin_profiles.values()}
        except (ValueError, TypeError, OSError, KeyError, RecursionError):
            raise ValueError("invalid_GALPI_CONNECTORS_FILE:" + section) from None

    def omit_public(self, address):
        # A mixed manifest can lose the opt-in and still serve pinned sources.
        # Explicit closed manifests remain strict about inconsistent declarations.
        if not self.implicit or self.network.internal(address):
            return False
        self.network.public_endpoint(address)
        return True

    def prepare(self, options):
        """Validate the entire file before making a database change or a request."""
        from .connectors import Problem, _probe_input, _validate

        for index, raw in enumerate(self.entries):
            try:
                if not isinstance(raw, dict) or raw.keys() - {
                    "key", "kind", "name", "description", "endpoint", "search_tool", "read_tool",
                    "search_param", "read_param", "models", "audience", "users", "orgs", "auth",
                    "header", "secret_file", "personal", "oauth", "auto_enable", "test_query",
                    "operations", "template", "read_only", "test_values", "test_read_values", "clovanote_workspace",
                }:
                    raise ValueError
                name = raw["key"]
                if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", name):
                    raise ValueError
                key = digest(("galpi.connector." + name).encode())[:32]
                if key in self.declarations or key in self.skipped:
                    raise ValueError
                if raw.get("template") in _WITHDRAWN or self.omit_public(raw["endpoint"]):
                    self.skipped.add(key)
                    continue
                item = _validate(raw, options, self.network, managed=True)
                auto = raw.get("auto_enable", False)
                if "clovanote_workspace" in raw:
                    from .clovanote_source import configure
                    if auto is not True:
                        raise ValueError
                    configure(item, raw, self.resources[item["oauth"]], self.network)
                    item.update(id=key, has_secret=False)
                    item["_managed"] = digest(dump(item).encode())
                    self.declarations[key] = Declaration(item, {}, None)
                    continue
                multi = "operations" in item
                if (type(auto) is not bool or auto != (("test_values" if multi else "test_query") in raw)
                        or (multi and "test_query" in raw) or (not multi and "test_values" in raw)
                        or ("test_read_values" in raw and (not auto or "read" not in item.get("operations", {})))):
                    raise ValueError
                probe = _probe_input(item, {k[5:]:v for k,v in raw.items() if k.startswith("test_")}) if auto else None
                headers, stamp = _credential(self.directory, raw, item)
                item.update(id=key, has_secret=bool(headers))
                item["_managed"] = digest(dump([item, stamp, probe]).encode())
                self.declarations[key] = Declaration(item, headers, probe)
            except (KeyError, TypeError, ValueError, OSError, Problem):
                raise ValueError(f"invalid_GALPI_CONNECTORS_FILE:connectors[{index}]") from None

    def prepare_defaults(self, models):
        """Only execution of reviewed operations gets these routes. Never discovery or live bindings."""
        from .connectors import _validate

        if not self.network.allow_public:
            self.runtime = NetworkPolicy([], False, self.directory, builtin_endpoints=internet_endpoints())
        options = dict(models=models, accounts={}, orgs=[])
        for template, spec in template_options(True).items():
            raw = dict(template=template, kind=spec["kind"], name=spec["name"], endpoint=spec["endpoint"],
                       read_only=True, auth="none", audience="all", models=list(models))
            item = _validate(raw, options, self.runtime)
            key = digest(("galpi.builtin.connector." + template).encode())[:32]
            item.update(id=key, has_secret=False, _builtin=True)
            item["_managed"] = digest(dump(item).encode())
            self.declarations[key] = Declaration(item, {}, None)

    def permitted(self, item):
        if "template" in item and not supported_template(item["template"]):
            return False
        if item.get("oauth"):
            profile = self.resources.get(item["oauth"])
            if not profile or item.get("_oauth") != profile["stamp"]:
                return False
        if item.get("_retired"):
            return False
        if "_profile" in item:
            from .connector_control import permitted
            try:
                return bool(permitted(self, item))
            except (KeyError, ValueError, TypeError):
                return False
        if "_managed" in item:
            binding = self.declarations.get(item["id"])
            if not binding or binding.item["_managed"] != item["_managed"]:
                return False
            if binding.item.get("_builtin") or binding.item.get("_clovanote"):
                return all(item.get(k) == value for k, value in binding.item.items())
        elif (item["endpoint"] in self.reserved or
              item.get("operations",{}).get("read",{}).get("endpoint") in self.reserved):
            return False
        try:
            read = item.get("operations", {}).get("read")
            return (item.get("_route", "") == self.network.fingerprint(item["endpoint"])
                    and (not read or item["_read_route"] == self.network.fingerprint(read["endpoint"])))
        except ValueError:
            return False
