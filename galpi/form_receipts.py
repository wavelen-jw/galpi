"""Receipts are visible only through a live invitation, never a public lookup by number."""
from .backend.store import digest, dump


def filename(value):
    # Multipart filenames are untrusted; keep only the visible basename.
    name = (value or "").replace("\\", "/").split("/")[-1]
    name = "".join(c for c in name if c.isprintable()).strip(" .")
    if not name or not name.lower().endswith(".hwpx"):
        return "제출본.hwpx"
    return name if len(name) <= 160 else name[:154] + "….hwpx"


def ticket(user, link):
    # Include the invitation and pre-submit version. A new invitation or an
    # independently submitted copy of the same bytes cannot satisfy this proof.
    attempt = getattr(link, "attempt", "")
    if not attempt:
        return ""
    return digest(dump([user, link.doc, link.token, link.version, attempt]).encode())


def issue(result, name, upload):
    return dict(id=result["id"], time=result["time"], number=result["number"],
                organization=name, filename=filename(upload), review=bool(result.get("review")))


def state(latest, proof, user, link):
    if not latest:
        return None
    latest = dict(latest)
    secret = ticket(user, link)
    if proof and proof.get("scope") == scope(user, link):
        latest["receipt"] = proof["receipt"]
        latest["confirmed"] = bool(secret and proof["attempt"] == secret)
    return latest


def scope(user, link):
    return digest(dump([user, link.doc, link.token]).encode())


def record(receipt, user, link):
    return dict(scope=scope(user, link), attempt=ticket(user, link), receipt=receipt)
