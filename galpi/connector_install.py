"""Offline installation check. Never send a probe, open a DB or log operator input."""
import argparse
import json
from types import SimpleNamespace
from urllib.parse import urlsplit

from . import institution_oidc
from .connector_config import Configuration
from .institution import Institution
from .model_usage import Settings


def validate_profiles(config, provider):
    """The same binding must be possible during setup and during operator testing."""
    from . import clovanote_source
    from .connectors import _authentication, Problem
    for profile in config.admin_profiles.values():
        spec = profile.public
        try:
            if spec["org"].strip() != spec["org"]:
                raise ValueError
            if spec["kind"] == "clovanote":
                item = dict(endpoint=spec["endpoint"], kind="get", audience="selected",
                            orgs=[spec["org"]], users=[])
                if not provider:
                    raise ValueError
                clovanote_source.configure(item, {"clovanote_workspace": "setup"},
                                           provider.resources[spec["oauth"]], config.network)
            else:
                _authentication(dict(header=spec["header"]), spec)
        except (ValueError, KeyError, TypeError, Problem):
            raise ValueError("invalid_GALPI_CONNECTORS_FILE:admin_profiles") from None


def summary(config, institution, provider, orgs, org=None):
    profiles = [p.public for p in config.admin_profiles.values() if org is None or p.public["org"] == org]
    endpoints = {p["endpoint"] for p in profiles}
    links = institution.links.values() if institution else orgs.keys()
    return dict(authentication="OIDC" if provider else "SSO" if institution else "local",
                mappedAccounts=sum(1 for uid in links if org is None or orgs.get(uid) == org),
                profiles=len(profiles), routes=len(endpoints),
                privateCA=sum(1 for url in endpoints if config.network.binding(url)[1] == "server"),
                secretReferences=sum(1 for p in profiles if p["auth"] != "none"),
                delegated=sum(1 for p in profiles if p["oauth"]))


def inspect_installation(origin):
    url = urlsplit(origin)
    if url.scheme != "https" or not url.hostname or url.username is not None or origin != "https://"+url.netloc:
        raise ValueError
    institution = Institution.configured()
    settings = Settings(institution)
    config = Configuration()
    from . import works_government as gov
    if config.network.allow_public or config.internet_defaults or not (config.admin_profiles or gov.enabled()):
        raise ValueError
    site = SimpleNamespace(institution=institution, config=SimpleNamespace(host=origin))
    provider = institution_oidc.configured(site, config.network)
    validate_profiles(config, provider)
    report = summary(config, institution, provider, settings.orgs)
    members = institution.links.values() if institution else settings.orgs.keys()
    mapped = {settings.orgs.get(uid) for uid in members}
    report["unmappedProfiles"] = sum(p.public["org"] not in mapped for p in config.admin_profiles.values())
    if gov.enabled():
        report.update(gov.inspect_profiles(origin, settings.orgs, mapped))
    return report


def main():
    parser = argparse.ArgumentParser(description="폐쇄망 기관 연결 설치 설정 검사")
    parser.add_argument("--origin", required=True, help="온AI 베타 HTTPS 원점")
    try:
        report = inspect_installation(parser.parse_args().origin)
    except (ValueError, TypeError, KeyError, OSError, AttributeError, ImportError, RecursionError):
        parser.exit(1, "설정 오류 · 기관 계정, 허용 경로, 인증서, 인증 참조와 위임 설정을 확인하세요.\n")
    print(json.dumps(report))
    if report["unmappedProfiles"]:
        parser.exit(1, "소속 계정이 없는 기관 연결이 있습니다. 계정 매핑을 확인하세요.\n")


if __name__ == "__main__":
    main()
