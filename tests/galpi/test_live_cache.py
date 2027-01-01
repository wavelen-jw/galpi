"""Only pinned, static editor resources are reusable in a shared frame."""
import gzip
import json
from pathlib import Path

import pytest

from galpi import team_link, team_panel
from galpi.backend.store import digest
from tests.galpi.test_accounts import browsers
from tests.galpi.test_teams import panel_host
from tests.galpi.test_website import FRAME, site


def test_live_cache_reuses_verified_shell_and_fonts(panel_host, monkeypatch):
    client = panel_host.a
    raw = b"<html><head></head><body>shared</body></html>"
    font = b"synthetic verified font"
    key = "public/fonts/Example.woff"
    stale = "public/fonts/Stale.woff2"
    index = Path("index.html")
    index.write_bytes(raw)
    manifest = json.dumps({
        "index.html": digest(raw), key: digest(font), stale: digest(b"new release")
    }).encode()
    Path("runtime-files.json").write_bytes(manifest)
    monkeypatch.setitem(team_panel.KITS, (team_panel.APP_2100, digest(manifest)), ("sdk", 3, "2.1.0"))
    assets = client.web.work.state.onedit.assets
    assets["/ai/editor/" + key] = font
    assets["/ai/editor/" + stale] = b"old release"
    client.web.team_link = link = team_link.configured(client.web)
    assert link.static["index.html"] == raw
    assert link.static[key] is font
    assert stale not in link.static
    index.write_bytes(b"changed after startup")

    root = FRAME + "/ai/live/"
    page = client.get(root)
    assert page.status_code == 200 and b"<body>shared</body>" in page.content
    assert page.content.count(b"/galpi-frame.js") == 1
    assert page.headers["cache-control"] == "no-store, no-transform"

    query = "?rhwp-sha256=" + digest(font)
    res = client.get(root + key + query)
    assert res.status_code == 200 and res.content == font
    assert res.headers["cache-control"] == "private, max-age=31536000, immutable"
    for suffix in ("", "?rhwp-sha256=" + "0" * 64, query + "&other=1"):
        res = client.get(root + key + suffix)
        assert res.status_code == 200 and res.content == font
        assert res.headers["cache-control"] == "no-store"
    assert not panel_host.calls
    missing = client.get(root + "public/fonts/Missing.woff" + query)
    assert missing.status_code == 404 and missing.headers["cache-control"] == "no-store"
    assert client.get(FRAME + "/ai/editor/" + key + query).status_code == 403


def test_live_cache_rejects_modified_or_linked_index(panel_host):
    page = Path("index.html")
    page.write_bytes(b"wrong release")
    with pytest.raises(ValueError, match="link_panel_index_mismatch"):
        team_link.configured(panel_host.a.web)
    page.unlink()
    page.symlink_to("dist/index.html")
    with pytest.raises(ValueError, match="link_panel_index_mismatch"):
        team_link.configured(panel_host.a.web)


def test_only_verified_boot_resources_are_hinted():
    stamp = "a" * 64
    wasm = f"assets/{stamp}-rhwp_bg.wasm"
    chunk = f"assets/{stamp}-chunk-ABCDEFGH.js"
    font = "public/fonts/HANBatang.woff"
    entries = {
        wasm: stamp, chunk: stamp, font: stamp, "public/fonts/HCRDotum.woff": stamp,
        "public/fonts/custom.otf": stamp, "public/fonts/HCRDotum.woff?x": stamp,
        f"assets/{stamp}-bad.js": stamp, f"assets/{'b' * 64}-rhwp_bg.wasm": stamp,
    }
    static = {k: b"pinned" for k in entries if not k.endswith("HCRDotum.woff")}
    optional = f"assets/{stamp}-chunk-HISTORY.js"
    entries[optional] = stamp
    static[optional] = b"optional"
    static[f"assets/{stamp}-ui-ABCDEFGH.js"] = (
        f'import"./{Path(chunk).name}";import("./{Path(optional).name}")'
    ).encode()
    hints = team_link.live_startup_hints(entries, static)
    assert hints.count('rel="modulepreload"') == hints.count('rel="preload"') == 1
    assert f'href="{wasm}?rhwp-sha256={stamp}"' in hints
    assert f'href="{chunk}"' in hints
    assert f'data-file="{font}"' in hints and f'href="{font}' not in hints
    assert "HCRDotum" not in hints and "custom.otf" not in hints and "bad.js" not in hints
    assert team_link.live_startup_hints(entries, {}) == ""
    shared = team_link.live_startup_hints(entries, static, shared_core=True)
    assert ".wasm" not in shared and chunk in shared and font in shared


def test_frame_leaves_live_transport_to_the_editor_for_every_kit(panel_host, monkeypatch):
    bridge = panel_host.a.web.work.state.onedit
    monkeypatch.setattr(bridge, 'team_panel', panel_host.link, raising=False)
    for supports_https in (False, True):
        monkeypatch.setattr(panel_host.link, 'native_live_https', supports_https, raising=False)
        script = panel_host.a.get(FRAME + "/galpi-frame.js")
        assert script.status_code == 200
        assert b"WebSocket" not in script.content
        assert b"X-Galpi-Live" not in script.content
        assert b"e.source !== parent || e.origin !== host || e.data?.type !== 'galpi-live-admitted'" in script.content
        assert b"transport.name = 'onedit-live-transport'" in script.content


def test_optional_transport_is_inert_on_empty_and_guest_frames(panel_host):
    link = panel_host.link
    shell = FRAME + "/ai/live/"
    assert b"live-transport" not in panel_host.a.get(shell).content
    link.parallel_redeem = True
    body = panel_host.a.get(shell).content
    assert body.count(b'name="galpi-live-transport" content="parallel-redeem-v1"') == 1
    assert b'name="onedit-live-transport"' not in body
    assert panel_host.a.get(shell + "?member=true").status_code != 200


def test_only_matching_verified_engine_has_a_compressed_variant(tmp_path):
    from starlette.datastructures import Headers
    from galpi.web_assets import editor_response, packed_engine

    source = b"test wasm" * 256
    compressed = b"synthetic encoded engine"
    sha = digest(source)
    key = f"assets/{sha}-rhwp_bg.wasm"
    static = {key: source}
    stamp = tmp_path / "onedit-live.encoding.json"
    packed = tmp_path / "onedit-live.wasm.br"
    stamp.write_text(json.dumps({"br": digest(compressed), "wasm": sha}))
    assert packed_engine(static, tmp_path) is None
    packed.write_bytes(b"stale")
    assert packed_engine(static, tmp_path) is None
    packed.write_bytes(compressed)
    assert packed_engine({key: b"other engine"}, tmp_path) is None
    engine = packed_engine(static, tmp_path)
    assert engine == (source, compressed)

    def response(accept, data=source, **extra):
        return editor_response(data, "application/wasm", engine, Headers({"Accept-Encoding": accept, **extra}))

    encoded = response("gzip, br, zstd")
    assert encoded.body == compressed
    assert encoded.headers["content-encoding"] == "br"
    assert encoded.headers["content-type"] == "application/wasm"
    assert encoded.headers["content-length"] == str(len(compressed))
    assert encoded.headers["vary"] == "Accept-Encoding"
    for accept in ("identity", "br;q=0, gzip", "gzip", "xbr", "br;q=bogus", ""):
        raw = response(accept)
        assert raw.body == source and raw.headers["vary"] == "Accept-Encoding"
        assert "content-encoding" not in raw.headers
    assert response("br", Range="bytes=10-20").body == source
    assert response("br", b"different data").body == b"different data"
    packed.unlink()
    packed.symlink_to(stamp)
    assert packed_engine(static, tmp_path) is None


def test_private_engine_keeps_asset_grant_and_no_store(panel_host, monkeypatch):
    c = panel_host.a
    bridge = c.web.work.state.onedit
    raw = b"mock engine"
    sha = digest(raw)
    key = f"assets/{sha}-rhwp_bg.wasm"
    bridge.assets["/ai/editor/" + key] = raw
    link = c.web.team_link
    link.static[key] = raw
    link.inventory[key] = sha
    link.engine = raw, b"packed"
    path = key + "?rhwp-sha256=" + sha
    private = FRAME + "/ai/editor/" + path
    assert c.get(private, headers={"Accept-Encoding": "br"}).status_code == 403
    public = c.get(FRAME + "/ai/live/" + path, headers={"Accept-Encoding": "identity"})
    assert public.content == raw and "immutable" in public.headers["cache-control"]
    monkeypatch.setattr(bridge, "asset_status", lambda cookie: "granted")
    result = c.get(private, headers={"Accept-Encoding": "identity"})
    assert result.content == raw and result.headers["cache-control"] == "no-store"
    assert result.headers["vary"] == "Accept-Encoding"
    assert c.get(private + "x").status_code == 404


def test_editor_code_requires_exact_bounded_gzip_variant(tmp_path):
    from galpi.web_assets import packed_editor_code

    data = b"body{color:#343434}" * 512
    key = f"assets/{digest(data)}-workspace-ui.css"
    static = {key: data}
    path = tmp_path / f"onedit-live.{digest(data)}.gz"
    packed = gzip.compress(data, mtime=0)
    assert not packed_editor_code(static, tmp_path)
    for blob in (b"broken", gzip.compress(data * 10), packed[:-1], packed + packed, gzip.compress(b"x" * len(data))):
        path.write_bytes(blob)
        assert not packed_editor_code(static, tmp_path)
    path.write_bytes(packed)
    assert not packed_editor_code(static, tmp_path, len(data) - 1)
    other = {n: data for n in ("index.html", "assets/live.js", key + ".hwpx", "public/" + key, key[:-3] + "wasm")}
    assert packed_editor_code({**static, **other}, tmp_path) == {key: (data, packed)}
    target = path.rename(tmp_path / "other")
    path.symlink_to(target)
    assert not packed_editor_code(static, tmp_path)


def test_editor_code_preserves_both_grants_cache_and_content(panel_host, monkeypatch):
    c = panel_host.a
    link = c.web.team_link
    bridge = c.web.work.state.onedit
    raw = b"const editor = {};" * 150
    key = f"assets/{digest(raw)}-ui-ABCD.js"
    packed = gzip.compress(raw, mtime=0)
    link.static[key] = bridge.assets["/ai/editor/" + key] = raw
    link.inventory[key] = digest(raw)
    link.packed_code[key] = raw, packed
    private = FRAME + "/ai/editor/" + key
    public = FRAME + "/ai/live/" + key
    assert c.get(private, headers={"Accept-Encoding": "gzip"}).status_code == 403
    monkeypatch.setattr(bridge, "asset_status", lambda cookie: "granted")
    for url, cache in ((public, "immutable"), (private, "no-store")):
        encoded = c.get(url, headers={"Accept-Encoding": "br, gzip"})
        assert encoded.content == raw and encoded.headers["content-encoding"] == "gzip"
        assert encoded.headers["content-length"] == str(len(packed))
        assert cache in encoded.headers["cache-control"] and encoded.headers["vary"] == "Accept-Encoding"
        for headers in ({"Accept-Encoding": "gzip;q=0"}, {"Accept-Encoding": "gzip", "Range": "bytes=0-4"}):
            plain = c.get(url, headers=headers)
            assert plain.content == raw and "content-encoding" not in plain.headers
    link.static[key] = b"changed"
    result = c.get(public, headers={"Accept-Encoding": "gzip"})
    assert result.content == b"changed" and "content-encoding" not in result.headers
