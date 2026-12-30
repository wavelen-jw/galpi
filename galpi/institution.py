"""Institution SSO boundary. Only trusted server middleware supplies this object."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import time

from .account_mail import AccountError


@dataclass(frozen=True, repr=False)
class VerifiedIdentity:
    issuer: str
    subject: str
    session_id: str
    expires_at: int


def _valid(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and value.isprintable() and value.strip() == value


class Institution:
    """Explicit, one-to-one links to existing workspaces. No email matching."""
    def __init__(self, config):
        if not isinstance(config, dict) or set(config) != {"issuer", "links"} or not _valid(config["issuer"]):
            raise ValueError("invalid institution config")
        self.issuer = config["issuer"]
        self.links: dict[str, str] = {}
        self.organizations: dict[str, str] = {}
        records = config["links"]
        if not isinstance(records, list) or not records:
            raise ValueError("missing institution links")
        assigned = set()
        for row in records:
            if not isinstance(row, dict) or set(row) - {"subject", "workspace", "org"} or not {"subject", "workspace"} <= row.keys():
                raise ValueError("invalid institution link")
            sub, uid = row["subject"], row["workspace"]
            if (not _valid(sub) or not isinstance(uid, str) or not re.fullmatch("[a-f0-9]{32}", uid)
                    or sub in self.links or uid in assigned):
                raise ValueError("invalid or duplicate institution link")
            if "org" in row:
                if not _valid(row["org"]) or len(row["org"]) > 128:
                    raise ValueError("invalid institution organization")
                self.organizations[uid] = row["org"]
            self.links[sub] = uid
            assigned.add(uid)

    @classmethod
    def configured(cls):
        mode = os.getenv("GALPI_AUTH_MODE", "local")
        path = os.getenv("GALPI_INSTITUTION_LINKS")
        if mode == "local" and not path:
            return None
        if mode != "institution" or not path or not Path(path).is_absolute():
            raise ValueError("check GALPI_AUTH_MODE and GALPI_INSTITUTION_LINKS")
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def resolve(self, scope):
        identity = scope.get("galpi.verified_identity")
        if (not isinstance(identity, VerifiedIdentity) or identity.issuer != self.issuer
                or not _valid(identity.subject) or not _valid(identity.session_id)
                or type(identity.expires_at) is not int or identity.expires_at <= time.time()):
            return None
        uid = self.links.get(identity.subject)
        if not uid:
            return None
        parts = [self.issuer, identity.subject, uid, identity.session_id]
        if uid in self.organizations:
            parts.append(self.organizations[uid])
        binding = json.dumps(parts)
        return uid, binding, identity.expires_at

    def validate(self, db):
        for uid in self.links.values():
            if not db.execute("""SELECT 1 FROM galpi_accounts WHERE workspace=? AND first_login IS NOT NULL
                              AND delivering=0 AND claim IS NULL AND temporary_until IS NULL""", (uid,)).fetchone():
                raise ValueError("institution link requires an active account")

    def login(self, accounts, scope, data, current):
        if data != {}:
            raise AccountError(400, "request")
        resolved = self.resolve(scope)
        if not resolved:
            raise AccountError(401, "institution_unavailable")
        return accounts.institution_session(*resolved, current)
