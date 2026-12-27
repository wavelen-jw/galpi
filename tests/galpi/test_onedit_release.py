"""Synthetic release transport. No Internet, private kit or working store required."""
from io import BytesIO
import json
import tarfile

import pytest

from galpi.onedit.assets import Config
from scripts import stage_onedit as release


def encode(obj):
    return json.dumps(obj, sort_keys=True).encode()


def manifest(files):
    return {name: release.sha(data) for name, data in files.items()}


def pack(folder, files):
    buf = BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as ar:
        for name, data in files.items():
            info = tarfile.TarInfo(folder+'/'+name)
            info.size = len(data)
            ar.addfile(info, BytesIO(data))
    return buf.getvalue()


def repository(version, *, wire=2, omit='', swapped=False, sums_ok=True):
    """Fake future versions only, with distinct contents for both artifacts."""
    tag = 'v'+version
    app = release.sha(version.encode())
    wasm = b'wasm '+version.encode()
    files = {'index.html': b'<head></head>'+version.encode(), 'assets/test.wasm': wasm,
             'asset-manifest.json': encode({'app': app, 'files': {'assets/test.wasm': release.sha(wasm)}}),
             'licenses/note.html': b'notice'}
    editor = dict(app=app, source=app, wasm=release.sha(wasm), ui=release.sha(files['index.html']))
    match = encode(dict(**editor, files=manifest(files)))
    proto = dict(protocol='onedit-host', contractVersion='onedit-ai/1.0')
    surface = dict(identity=dict(**proto, apiVersion='1.0', transportVersion=wire, source=app),
                   methods={m: {'scope': scope} for scope, names in release.METHODS.items()
                            for m in names.split() if m != omit})
    package = 'onedit-ai-host-sdk'
    name = f'{package}-{version}.tgz'
    components = {'index.d.ts': b'', 'index.js': version.encode()}
    sdk = {
        'package.json': encode(dict(name=package, version=version)),
        'METADATA.json': encode(dict(package=package, version=version, **proto, editor=editor,
                                     sample={'editor-runtime.json': release.sha(match)})),
        'sample/editor-runtime.json': match,
        'SDK-DIST-SHA256.json': encode(manifest(components)),
        'schema/surface.json': encode(surface),
        **{'dist/'+k: v for k, v in components.items()},
    }
    sdk['MANIFEST.json'] = encode(manifest(sdk))
    if swapped:
        files['index.html'] = b'<head></head>wrong runtime'
    blobs = {name: pack('package', sdk), release.RUNTIME: pack('runtime', files)}
    sums = ''.join(f'{h}  {key}\n' for key, h in manifest(blobs).items())
    blobs['SHA256SUMS'] = sums.encode() if sums_ok else b'wrong digest'
    base = f'{release.DOWNLOAD}/{tag}/'
    data = dict(tag_name=tag, draft=False, prerelease=False,
                html_url=f'https://github.com/{release.REPO}/releases/tag/{tag}',
                assets=[dict(name=k,state='uploaded',size=len(v),digest='sha256:'+release.sha(v),
                             browser_download_url=base+k) for k, v in blobs.items()])
    routes = {base+k: v for k, v in blobs.items()}
    requests = []

    def fetch(url, limit):
        requests.append(url)
        return encode(data) if url==release.API+'/latest' else routes[url]
    return fetch, requests, data, routes


def test_next_build_advances_both_and_previous_build_still_works(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    kit = tmp_path/'.onedit'
    dist = tmp_path/'dist'
    dist.mkdir()
    first, requests, _, _ = repository('1.5.1')
    one = release.sync(kit, fetch=first)
    assert len(requests)==4
    assert release.sync(kit, fetch=first)==one
    assert len(requests)==5  # No repeated downloads of unchanged archives.
    (dist/'onedit.json').write_bytes((one/'release.json').read_bytes())
    config = Config('https://chat.test','https://editor.test', kit)
    first_stamp, before = config.assets()
    assert b'1.5.1' in before['/ai/editor/']
    assert '/ai/editor/licenses/note.html' not in before
    newer, _, _, _ = repository('1.5.2')
    two = release.sync(kit, fetch=newer)
    assert (kit/'current').resolve()==two and (two/'sdk/dist/index.js').read_bytes()==b'1.5.2'
    assert config.assets()==(first_stamp,before)  # Only a completed chat build changes the binding.
    (dist/'onedit.json').write_bytes((two/'release.json').read_bytes())
    stamp, after = config.assets()
    assert b'1.5.2' in after['/ai/editor/'] and stamp!=first_stamp
    with pytest.raises(ValueError, match="downgrade"):
        release.sync(kit, fetch=first)
    assert release.sync(kit, pin='1.5.1', offline=True)==one
    assert (kit/'current').resolve()==one
    assert config.assets()==(stamp,after)


@pytest.mark.parametrize('kw,reason',[
    ({'wire':3},'Host API'),
    ({'omit':'releaseExport'},'permission'),
    ({'omit':'pinTarget'},'permission'),
    ({'swapped':True},'mismatched runtime'),
    ({'sums_ok':False},'SHA256SUMS'),
])
def test_bad_update_cannot_displace_good_pair(tmp_path,kw,reason):
    first = release.sync(tmp_path,fetch=repository('1.5.1')[0])
    with pytest.raises(ValueError,match=reason):
        release.sync(tmp_path,fetch=repository('1.5.2',**kw)[0])
    assert (tmp_path/'current').resolve()==first
    assert list((tmp_path/'releases').iterdir())==[first]


def test_network_fallback_requires_an_intact_cached_pair(tmp_path):
    def down(*_):
        raise ConnectionError
    with pytest.raises(ConnectionError):
        release.sync(tmp_path,fetch=down)
    installed = release.sync(tmp_path,fetch=repository('1.5.1')[0])
    assert release.sync(tmp_path,fetch=down)==installed
    (installed/'sdk/dist/index.js').write_bytes(b'bad')
    with pytest.raises(ValueError,match='digest'):
        release.sync(tmp_path,fetch=down)


def test_mutation_untrusted_origin_and_prerelease_rejected(tmp_path):
    fetch,_,metadata,files = repository('1.5.1')
    pair = release.sync(tmp_path,fetch=fetch)
    fetch,requests,metadata,files = repository('1.5.1',swapped=True)
    with pytest.raises(ValueError,match='replaced'):
        release.sync(tmp_path,fetch=fetch)
    metadata['prerelease'] = True
    with pytest.raises(ValueError,match='untrusted'):
        release.sync(tmp_path,fetch=fetch)
    metadata['prerelease'] = False
    metadata['assets'][0]['browser_download_url'] = 'https://unauthorized.test/a.tgz'
    with pytest.raises(ValueError,match='unexpected'):
        release.sync(tmp_path,fetch=fetch)
    assert requests==[release.API+'/latest']*3
    assert (tmp_path/'current').resolve()==pair


def test_corrupt_archive_and_bad_runtime_rejected(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    fetch,_,_,routes = repository('1.5.1')
    key = next(k for k in routes if k.endswith(release.RUNTIME))
    routes[key] = b'bad'
    with pytest.raises(ValueError,match='digest'):
        release.sync(tmp_path,fetch=fetch)
    assert not (tmp_path/'current').exists()
    path = release.sync(tmp_path,fetch=repository('1.5.1')[0])
    (tmp_path/'dist').mkdir()
    stamp = (path/'release.json').read_bytes()
    (tmp_path/'dist/onedit.json').write_bytes(stamp+b' ')
    config = Config('https://chat.test','https://editor.test',tmp_path)
    with pytest.raises(ValueError,match='build_mismatch'):
        config.assets()
    (tmp_path/'dist/onedit.json').write_bytes(stamp)
    (path/'runtime/assets/test.wasm').write_bytes(b'bad')
    with pytest.raises(ValueError,match='unverified_runtime'):
        config.assets()


def test_archive_paths_and_links(tmp_path):
    assert release.unpack(pack('./runtime', {'a': b'ok'}), tmp_path/'valid', 'runtime', 10) == {'a'}
    with pytest.raises(ValueError,match='unsafe'):
        release.unpack(pack('./runtime',{'../out':b'bad'}), tmp_path/'bad','runtime',1024)
    with pytest.raises(ValueError,match='unsafe'):
        release.unpack(pack('package',{'../out':b'bad'}), tmp_path/'x','package',1024)
    assert not (tmp_path/'out').exists()
    buf=BytesIO()
    with tarfile.open(fileobj=buf,mode='w:gz') as ar:
        record=tarfile.TarInfo('package/link')
        record.type=tarfile.SYMTYPE
        record.linkname='../out'
        ar.addfile(record)
    with pytest.raises(ValueError,match='unsafe'):
        release.unpack(buf.getvalue(),tmp_path/'x','package',1024)


def test_dev_pair_has_separate_selector_and_preserves_host_save(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    base = release.sync(tmp_path, fetch=repository('1.8.2')[0])
    handoff = tmp_path/'handoff'
    (handoff/'kit').mkdir(parents=True)
    routes = repository('2.0.1')[-1]
    pins = []
    for filename in ('onedit-ai-host-sdk-2.0.1.tgz', release.RUNTIME):
        data = routes[f'{release.DOWNLOAD}/v2.0.1/{filename}']
        (handoff/'kit'/filename).write_bytes(data)
        pins.append(release.sha(data))
    (handoff/'SHA256SUMS').write_bytes(routes[f'{release.DOWNLOAD}/v2.0.1/SHA256SUMS'].replace(b'  ', b'  kit/'))
    with pytest.raises(ValueError, match='invalid SHA256SUMS'):
        release.stage_dev_201(handoff, tmp_path)
    monkeypatch.setattr(release, 'DEV_201', tuple(pins))
    pair = release.stage_dev_201(handoff, tmp_path)
    assert (tmp_path/'current').resolve() == base
    (tmp_path/'dist').mkdir()
    (tmp_path/'dist/onedit.json').write_bytes((pair/'release.json').read_bytes())
    _, files = Config('https://chat.test','https://editor.test',tmp_path).assets()
    assert b'onedit-host-save" content="request-v1"' in files['/ai/editor/']
    assert b'modern-v1' in files['/ai/editor/']


def test_check_built_site_compares_bundled_pair_to_public_release(tmp_path):
    first = repository('1.5.3')[0]
    second = repository('1.6.0')[0]
    kit = tmp_path/'.onedit'
    old = release.sync(kit, fetch=first)
    stamp = tmp_path/'dist'/'onedit.json'
    stamp.parent.mkdir()
    stamp.write_bytes((old/'release.json').read_bytes())
    assert release.verify_build(tmp_path, fetch=first) == '1.5.3'
    new = release.sync(kit, fetch=second)
    # Updating 'current' does not update a previous production bundle.
    with pytest.raises(ValueError, match='latest public SDK'):
        release.verify_build(tmp_path, fetch=second)
    stamp.write_bytes((new/'release.json').read_bytes())
    assert release.verify_build(tmp_path, fetch=second) == '1.6.0'
    (new/'runtime/index.html').write_text('stale runtime')
    with pytest.raises(ValueError, match='digest'):
        release.verify_build(tmp_path, fetch=second)


@pytest.mark.parametrize("version", ["1.8.0", "2.0.0", "2.0.2"])
def test_pinned_offline_import_refuses_mixed_pair(tmp_path, version):
    names = (f"onedit-ai-host-sdk-{version}.tgz", release.RUNTIME)
    (tmp_path / "SHA256SUMS").write_text("".join(
        f"{h}  {n}\n" for h, n in zip(release.PUBLIC[version], names)
    ))
    (tmp_path / names[0]).write_bytes(b"same version but not the published SDK")
    root = tmp_path / "kit"
    with pytest.raises(ValueError, match="digest mismatch"):
        release.sync(root, pin=version, directory=tmp_path)
    assert not (root / "current").exists()


def test_flat_handoff_checks_identity_and_runtime_before_install(tmp_path, monkeypatch):
    version = "2.0.21"
    root = tmp_path / "kit"
    sdk = f"onedit-ai-host-sdk-{version}.tgz"
    link = "onedit-link-workspace.tar.gz"
    routes = repository(version)[-1]
    files = {n: routes[f"{release.DOWNLOAD}/v{version}/{n}"] for n in (sdk, release.RUNTIME)}
    files[link] = b"test link server"
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    hashes = manifest(files)
    monkeypatch.setitem(release.DEV_PAIRS, version, (hashes[sdk], hashes[release.RUNTIME]))
    monkeypatch.setitem(release.DEV_LINKS, version, hashes[link])
    (tmp_path / "SHA256SUMS").write_text("".join(f"{h}  {name}\n" for name, h in hashes.items()))
    with tarfile.open(fileobj=BytesIO(files[sdk])) as archive:
        editor = json.loads(release.member_bytes(archive, "package/METADATA.json"))["editor"]
    with tarfile.open(fileobj=BytesIO(files[release.RUNTIME])) as archive:
        asset_data = release.member_bytes(archive, "runtime/asset-manifest.json")
    pin = {k: editor[k] for k in ("app", "ui", "wasm")}
    pin.update(productionSource=release.DEV_SOURCES[version], sdkEditor=editor["app"],
               manifest=release.sha(asset_data), assetCount=1)
    for field in ("productionSource", "ui", "manifest", "assetCount"):
        (tmp_path / "PIN.json").write_bytes(encode({**pin, field: "mismatch"}))
        with pytest.raises(ValueError, match="development"):
            release.stage_handoff(tmp_path, version, root)
        assert not (root / "releases" / version).exists()
    (tmp_path / "PIN.json").write_bytes(encode(pin))
    assert release.stage_handoff(tmp_path, version, root) == root / "releases" / version
    assert not (root / "current").exists()


@pytest.mark.parametrize("version", ["2.0.4", "2.0.5", "2.0.7", "2.0.9", "2.0.10", "2.0.17", "2.0.18", "2.0.19", "2.0.21","2.0.26", "2.0.32", *release.LIVE_KITS])
def test_dev_requires_matching_collaboration_archive(tmp_path, version):
    root = tmp_path / "kit"
    assets = tmp_path if version in release.FLAT_HANDOFFS else tmp_path / "assets"
    assets.mkdir(exist_ok=True)
    names = (f"onedit-ai-host-sdk-{version}.tgz", release.RUNTIME, "onedit-link-workspace.tar.gz")
    hashes = (*release.DEV_PAIRS[version], release.DEV_LINKS[version])
    if version in release.FLAT_HANDOFFS:
        kit = release.LIVE_KITS.get(version, {})
        source_key = "developmentSource" if "developmentSource" in kit else "productionSource"
        pin = {source_key: release.DEV_SOURCES[version], "app": kit.get("app", "test"), "sdkEditor": "other"}
        (tmp_path / "PIN.json").write_bytes(encode(pin))
        with pytest.raises(ValueError, match="unexpected development kit"):
            release.stage_handoff(tmp_path, version, root)
        (tmp_path / "PIN.json").write_bytes(encode({**pin, "sdkEditor": pin["app"]}))
    else:
        (tmp_path / "DEV-PIN.json").write_bytes(encode({
            "version": version, "artifacts": dict(zip(names, hashes, strict=True)),
        }))
    sums = assets / "SHA256SUMS"
    lines = [f"{value}  {name}\n" for name, value in zip(names, hashes, strict=True)]
    sums.write_text("".join(lines[:2]))
    with pytest.raises(ValueError, match="invalid SHA256SUMS"):
        release.stage_handoff(tmp_path, version, root)
    sums.write_text("".join(lines))
    (assets / names[-1]).write_bytes(b"previous server")
    with pytest.raises(ValueError, match="development asset mismatch"):
        release.stage_handoff(tmp_path, version, root)
    assert not root.exists()


@pytest.mark.parametrize("version", list(release.LIVE_KITS))
def test_live_rejects_legacy_and_mixed_builds(tmp_path, monkeypatch, version):
    from galpi.team_panel import KITS, Panel

    current = release.LIVE_KITS[version]["app"]

    old_app = "606d5110d96dfbec82adb9a424ae2492a171be8a47fb252e3195cedac2bdd8e4"
    old = "11c91b393874da08be6a9076422b31fdc5a0839d4af824b21da5c999faf377c1"
    monkeypatch.chdir(tmp_path)
    dist = tmp_path / "dist"
    dist.mkdir()
    state = {"pin": {"app": current}}
    inventory = next(key for app, key in KITS if app == current)
    sdk, phase, paired_version = KITS[current, inventory]
    assert paired_version == version
    assert phase == 3
    # The previous kit and any mixed combination must fail.
    (dist / "onedit-live.sha256").write_text(sdk)
    (dist / "onedit-live.app").write_text(old_app)
    (dist / "onedit.json").write_bytes(encode({"version": "2.0.32"}))
    with pytest.raises(ValueError, match="link_panel_kit_mismatch"):
        Panel(None, {"pin": {"app": old_app}}, old)
    with pytest.raises(ValueError, match="link_panel_kit_mismatch"):
        Panel(None, state, old)
    with pytest.raises(ValueError, match="link_panel_app_mismatch"):
        Panel(None, state, inventory)
    (dist / "onedit-live.app").write_text(current)
    other_version = "2.1.0" if version == "2.1.1" else "2.1.1"
    (dist / "onedit.json").write_bytes(encode({"version": other_version}))
    with pytest.raises(ValueError, match="link_personal_editor_mismatch"):
        Panel(None, state, inventory)


@pytest.mark.parametrize("version", [v for v, pin in release.LIVE_KITS.items() if "developmentSource" in pin])
def test_live_development_kit_requires_matching_source(tmp_path, version):
    root = tmp_path / "staged"
    with pytest.raises(ValueError, match="unsupported stable"):
        release.number(version)
    for wrong_key in ({"productionSource": release.DEV_SOURCES[version]},
                      {"developmentSource": release.DEV_SOURCES["2.1.1"]}):
        app = release.LIVE_KITS[version]["app"]
        pin = {**wrong_key, "app": app, "sdkEditor": app}
        (tmp_path / "PIN.json").write_bytes(encode(pin))
        with pytest.raises(ValueError, match="unexpected development kit"):
            release.stage_handoff(tmp_path, version, root)
    assert not root.exists()


def test_known_public_pin_checks_direct_download_without_metadata_api():
    def fetch(url, limit):
        assert url.startswith(release.DOWNLOAD + "/v2.0.2/")
        return b"untrusted"

    version, hashes, names, read = release.resolve(fetch, "2.0.2", False)
    assert hashes == release.PUBLIC[version]
    for name in names:
        with pytest.raises(ValueError, match="digest mismatch"):
            read(name, 100)
