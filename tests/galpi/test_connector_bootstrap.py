"""Use an offline portal, real Galpi app construction and an isolated member database."""
import json
import os

import pytest

from galpi.connector_install import inspect_installation
from galpi.website import Site
from tests.galpi.test_connector_control import lab, notes_lab, browsers, settings, site, post, apply, user, FIRST


def test_install_and_restart(lab, tmp_path):
    c, _, portal, _, calls, restart, draft = lab
    origin = c.web.config.host
    links = tmp_path/"links.json"
    source = json.loads(links.read_text())
    source["links"][1]["org"] = "another institution"
    links.write_text(json.dumps(source))
    config = tmp_path/"connectors.json"
    obj = json.loads(config.read_text())
    obj["routes"][-1]["ca_file"] = "institution-ca.pem"
    config.write_text(json.dumps(obj))
    status = inspect_installation(origin)
    assert status == dict(authentication="OIDC", mappedAccounts=2, profiles=3,
                          routes=2, privateCA=1, secretReferences=1, delegated=1, unmappedProfiles=0)
    assert not calls and not portal.calls
    restart()
    active = apply(c, draft("archive"))
    def rebuild():
        return Site.members(c.web.legacy, c.web.work, c.web.archive).connectors
    reg = rebuild()
    uid = c.headers["X-Galpi-Workspace"]
    other = reg.site.institution.links["other"]
    from galpi.connectors import _one
    with reg.store.db() as db:
        item = _one(db, active["id"])
        assert reg.allowed(item, uid, "luna")
        assert not reg.allowed(item, other, "luna")
        assert FIRST not in str(item) and "private.token" not in str(item)
    # A replacement can preserve mtime, e.g. an archive restore.
    secret = tmp_path/"private.token"
    original = secret.stat()
    secret.write_text("fixture-v2")
    os.utime(secret, ns=(original.st_atime_ns, original.st_mtime_ns))
    reg = rebuild()
    with reg.store.db() as db:
        row = _one(db, active["id"])
        assert not row["enabled"] and row["revision"] > item["revision"]


def test_preflight_blocks_bad_config(lab, tmp_path):
    c, _, _, _, calls, restart, draft = lab
    path = tmp_path/"connectors.json"
    obj = json.loads(path.read_text())
    active = apply(c, draft("archive"))
    before = post(c,"office.list")["items"]
    for changes in [dict(auth="header", header="Host"), dict(endpoint="https://other.internal"),
                    dict(secret_file="missing"), dict(org=" bad")]:
        row = dict(obj["admin_profiles"][1], **changes)
        path.write_text(json.dumps(dict(obj, admin_profiles=[row])))
        with pytest.raises(ValueError):
            inspect_installation(c.web.config.host)
        with pytest.raises(ValueError):
            restart()
        assert post(c,"office.list")["items"] == before
    assert user(c,"search",active,query="자료")["records"]
