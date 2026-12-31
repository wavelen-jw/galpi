"""Check closed-installation settings before opening any provider or reading secrets."""
from ipaddress import ip_address, ip_network
import os
import re


# These paths do not use the pinned connector network policy. A credential
# file is a connection setting too, even when the corresponding key is unset.
_CONFLICTS = (
    "OPENAI_API_KEY", "UPSTAGE_API_KEY", "OPENROUTER_API_KEY",
    "CHATNEXT_APPROVED_KEY_FILE", "GALPI_GEMMA_KEY_FILE",
    "GALPI_INKLING_KEY_FILE", "GALPI_INKLING_ACCOUNTS", "GALPI_INKLING_ROUTE",
    "CHATNEXT_LOCAL_URL", "GALPI_WEB_SEARCH_TOKEN",
    "GALPI_COLLECTION_WORKS_FILE", "GALPI_COLLECTION_IMAP_FILE", "GALPI_LIVE_SOURCES_FILE",
    "GALPI_EMBED_API_URL", "GALPI_EMBED_API_TOKEN_FILE",
)
_PRIVATE = tuple(ip_network(cidr) for cidr in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7",
))


def enabled() -> bool:
    flag = os.getenv("GALPI_CLOSED_MODE", "0")
    if flag not in ("0", "1"):
        raise ValueError("invalid_GALPI_CLOSED_MODE")
    return flag == "1"


def _relay(host: str) -> bool:
    # No DNS during startup. The installer must restrict DNS and actual egress
    # to the approved internal relay, including for split-horizon agency names.
    try:
        address = ip_address(host)
    except ValueError:
        pass
    else:
        return "%" not in host and (address.is_loopback or any(address in net for net in _PRIVATE))
    name = host.lower().removesuffix(".")
    if (not host.isascii() or len(name) > 253
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                       for label in name.split("."))
            or re.fullmatch(r"(?:0x[a-f0-9]+|[0-9]+)(?:\.(?:0x[a-f0-9]+|[0-9]+))*", name)
            or ("." + name).endswith((".gmail.com", ".googlemail.com", ".google.com"))):
        return False
    return (name == "localhost" or name.endswith((".internal", ".local", ".lan", ".intra"))
            or host == os.getenv("GALPI_CLOSED_SMTP_HOST"))


def validate_environment() -> None:
    """Report only fixed setting names. Never echo addresses, paths or values."""
    if not enabled():
        return
    if os.getenv("GALPI_CONNECTORS_MODE") != "closed":
        raise ValueError("closed_requires_GALPI_CONNECTORS_MODE")
    conflicts = [name for name in _CONFLICTS if os.getenv(name)]
    # search_web.configured() treats the presence of even an empty URL as enabled.
    if "GALPI_WEB_SEARCH_URL" in os.environ:
        conflicts.append("GALPI_WEB_SEARCH_URL")
    if os.getenv("CHATNEXT_EMBED_DEVICE") == "api":
        conflicts.append("CHATNEXT_EMBED_DEVICE")
    delivery = os.getenv("GALPI_ACCOUNT_DELIVERY", "screen")
    if delivery in ("smtp", "smtp-otp"):
        if not _relay(os.getenv("GALPI_SMTP_HOST", "")):
            conflicts.append("GALPI_SMTP_HOST")
    elif delivery != "screen":
        conflicts.append("GALPI_ACCOUNT_DELIVERY")
    if conflicts:
        raise ValueError("closed_conflict:" + ",".join(conflicts))
