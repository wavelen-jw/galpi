"""Shared PostgreSQL connections and identifier handling for Galpi tooling."""

from importlib import import_module
import re


def postgres(*, service=None, writable=False):
    # Live requests check permissions on the same writer as their updates.
    # Offline readers retain the operator's libpq service and routing policy.
    # Bound black-holed pooled sockets too. connect_timeout only covers new TCP connections.
    options = dict(target_session_attrs="read-write", tcp_user_timeout=6000,
                   keepalives_idle=6, keepalives_interval=2, keepalives_count=3) if writable else {}
    return import_module("psycopg").connect("", connect_timeout=4, service=service, **options)


def ident(value):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,62}", value):
        raise ValueError("unsupported_identifier")
    return '"' + value + '"'


def statement(template, *names):
    """Quote identifiers with the driver. Values always use parameters."""
    sql = import_module("psycopg.sql")
    return sql.SQL(template).format(*(sql.Identifier(name) for name in names))
