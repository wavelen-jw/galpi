"""Shared PostgreSQL connections and identifier handling for Galpi tooling."""

from importlib import import_module
import re


def postgres(*, service=None):
    return import_module("psycopg").connect("", connect_timeout=4, service=service)


def ident(value):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,62}", value):
        raise ValueError("unsupported_identifier")
    return '"' + value + '"'


def statement(template, *names):
    """Quote identifiers with the driver. Values always use parameters."""
    sql = import_module("psycopg.sql")
    return sql.SQL(template).format(*(sql.Identifier(name) for name in names))
