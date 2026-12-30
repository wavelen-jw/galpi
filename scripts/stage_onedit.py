"""Resolve and verify one public Onedit release at build time. No network at chat time."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tarfile
import tempfile
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

REPO = 'wavelen-jw/onedit'
API = f'https://api.github.com/repos/{REPO}/releases'
DOWNLOAD = f'https://github.com/{REPO}/releases/download'
RUNTIME = 'onedit-sdk-editor-runtime.tar.gz'
FLOOR = '1.5.0'
PINS = ('a052acc8b65842b59773c6d5a3c4c2c396d98a108d7eaf36640102bd7d054ce1',
        'c30f58037f6128546d0b80ce0afe7fb750c0597dcc98bda1b5318941f6a1d2c6')
PUBLIC = {FLOOR: PINS, '1.8.0': (
    '07d02883a778d6581789b7dbe35da117069ae3197de848219472b2f16962a63a',
    'e00bf691442a375424acabb1dbbec67d36b944dc0dead694baa475e7ebbd0cde',
), '2.0.2': (
    'd26626fead0d83050ae498a38baa35eed1ed1c5c61ded04c32b9425dd108e713',
    '4635df76196cef82a08e66e33d130367593f1969dc962b7641191c21e022755e',
), '2.0.0': (
    '34cca462b5ebe65dd2b848ab4932e7b98a5b537f338af5381d41c878d1d9f078',
    '87a8cfe3d4c5e618418fe07407e912e955ec0744fe188eadcf5571b9bc8e7bce',
)}
ROOT = Path(__file__).resolve().parents[1]/'.onedit'
# Isolated handoff. Never resolve this build via the public release selector.
DEV_201 = ('0c7ca3e6f06ed29c394f25520df717b7d583a6b2d1e12ac45fcfe448e534bf82',
           '3244dc3260b6693e9800ce870e74a1d2509ac12e70c86dbf29fd26d92e899be0')
DEV_204 = ('52fc209bf52e70ac2cca164a4c4392a391bd3ef59813f1bac9c818b2745bc399',
           '2075f4210220cb03fd4e9b4f9dfddf812d5ba53d08a873db9639d5b27eeb17ca')
DEV_LINK_204 = '6d295b1c129c215a45396a56eecf63a1869fdae6c683324f7f2f91dfcbbf9c92'
DEV_205 = ('a794a91fc4eabdc68eb5f88061bc14e06d59e1b0e5342311ce33b94faf7ff735',
           '4dd595014720624c9c10cb9ade83aabf2843cfdab64c392622bfcb4ea5b81748')
DEV_LINK_205 = 'b1a69b12aa611572ad2ba0cb148aee2636bef85dcf7347cb7647e76334bf7165'
DEV_207 = ('528ce16cd4838116d1018c1dd657926d9ae361be8ab2eff4127f603e6557de64', 'ca6ffe7e1aec3f23dedeaf6a57e69f7f1ae83f94c7c8ba7962be85b5a3bc89f4')
DEV_LINK_207 = '5f380cb23634b45e0d5c29e0b1913401a16cae1f8cff73d1bfcaf1c44a532eb1'
DEV_209 = ('d3d8fc96bed4b0e63cc6d18259f5ab4164b2b66c491c09d315e518d2d1413b69', '00175d223b9614a010e9a16bb0125e64ceeac43b400743dad9d7a7f90d18c9d5')
DEV_LINK_209 = '232b3bd436bf2983b209d608ff26ee1156be23b2b27c6969cc7f83b60bdbfe64'
DEV_210 = ('92ce4769acd3ba3c0cfebbb6972aa64aaa2f755287240ee3ad643af094c9ea30', '854c15d0886654a1bfb9632dca6e4fc5c95474aabe2eb1f3bce00cd6a65e8cf6')
DEV_LINK_210 = 'ff854fe7d34d2da1cd09ac7e358e212fb17a8b4ca313aa7b622b3c4073a279cc'
DEV_217 = ('4abcebc88ed5aded57b4d66dc578ad590a4df9ff29dc72dca87e231cdc10fc47', 'aa004157ff1dfdddd9fc0f5a9795a7fdd40b34eff2ffafe07cd3d36a95ef5c2a')
DEV_LINK_217 = '2c578bc571e688875f416e6f127bf041af66c483bc9b9005df3956065698bb83'
DEV_218 = ('b9aeaea1f60787932ba0b2dc463162ac619661caf5a5d908bdc3b3753df59301', '65e4bac565c7b9ad1d198860c5f1fc1594bb8408af0e9260cec574736459cfc9')
DEV_LINK_218 = 'dbdcd8de8d0e42812deeaeca82e736ed96de307032fa19a22045f971f6665757'
DEV_219 = ('92200be75513b79c245299e674a2c3835c00bd859f03101d342f325c9b7a7771', '996666d361ab44c6855d6bd780dd1bcc40f06bf204aed0bd55863b2611c6d1fd')
DEV_LINK_219 = '7e92a7b3aef0fd76e48f8d70228a6b3e58c0be195aa3788f61f93fa208c364ad'
DEV_221 = ('00c99418bd6258c5f3b3b3b81d683ed6dee785f64dd52ebddc7058242f444802', '36a42cc563542b8c0595de11bbae7f657e29f13628dbb3c197366571c24d46bb')
DEV_LINK_221 = '74f16e77512c28c35af97b277b81f18041f13410c1f4149036a7d7e3da03e95f'
DEV_232 = ('4c9449c1fb27ac690228af36028a385a5dc1f0c95825808ce32ff2b8496e99b5', '40d490d8c2ff127fa9d4fe6de1e37fb5f41fdae0ee9e9d2344271450f8f95939')
DEV_LINK_232 = '2efeadec73ab400e6e311413fc79bb5cb58afb411882f527edf3922ccf5a109c'
DEV_231 = ('b8d4df8cd43ff7c5a76a3b9300e39ecb8a1256888cb06d71d7725f21a8f526f6', '69fdbb0cafc97c0622e6b7b80d372f36527588f55f273c12baad6a0db97f9a13')
DEV_LINK_231 = '00578bdad4fd64f3536e2059a03a385f3d2b8989e04fda883df101c2640a6437'
DEV_230 = ('539a897f6845be3f4d993eeadbafd4016902382d81e9bd11c5a082b48bc4f612', 'cfe78fdd3d5328bfb419ced4f112ee3da6f83e77f0b1f5fbb9822372408d86e8')
DEV_LINK_230 = 'bea01e2ff1bee369fa3f1109ec97717941fdeab7fe8558b69af364d1ef27591c'
DEV_229 = ('fa816772e08281bec320f8969a1d9cb3ac48518f31c0516b18a302b6e2f8cc97', 'c29f022028c8bbc381b7178d96d120d1386f9299cc01d87083dcb0ff468e9551')
DEV_LINK_229 = '3c8a0f1427ef6357dda8a076148fb0e87933e9bbc352c95f995cb8531a702d21'
DEV_227 = ('f0a9ac023265b2b291c05535f90f09ffa645e4d3aac9641dbd013a39031cbce2', 'a84b374a65627b592ace3e498c9270cefaa78486b8e4214b26701b7ad669d9b9')
DEV_LINK_227 = 'ed6139a912231bf0263e22146d6ca11ebd1a6761cb76a069270ba1142f4ae143'
DEV_226 = ('64b78f79a9719d2f0571bd869be73f955d35834ceed70462c427ac84810a75ff', 'b9b155af5f753593789acca300b419f764cdbe31646f9fa649404a0a2e50bf03')
DEV_LINK_226 = '70de37ca657d158f4e22917de0b8a17d9ae3f70a996cb525c3621bfaf56bc95b'
DEV_LINKS = {'2.0.32': DEV_LINK_232, '2.0.31': DEV_LINK_231, '2.0.30': DEV_LINK_230, '2.0.29': DEV_LINK_229, '2.0.27': DEV_LINK_227, '2.0.26': DEV_LINK_226, '2.0.21': DEV_LINK_221, '2.0.19': DEV_LINK_219, '2.0.18': DEV_LINK_218, '2.0.17': DEV_LINK_217, '2.0.10': DEV_LINK_210, '2.0.9': DEV_LINK_209, '2.0.4': DEV_LINK_204, '2.0.5': DEV_LINK_205, '2.0.7': DEV_LINK_207}
DEV_PAIRS = {'2.0.32': DEV_232, '2.0.31': DEV_231, '2.0.30': DEV_230, '2.0.29': DEV_229, '2.0.27': DEV_227, '2.0.26': DEV_226, '2.0.21': DEV_221, '2.0.19': DEV_219, '2.0.18': DEV_218, '2.0.17': DEV_217, '2.0.10': DEV_210, '2.0.9': DEV_209, '2.0.4': DEV_204, '2.0.5': DEV_205, '2.0.7': DEV_207}
DEV_SOURCES = {'2.0.32': '4f59d8ab7f9adcc9138d200725db1ae8ab312351', '2.0.31': 'edcfe44bb792dc4ebf9ed39adc7b58680151d9b6', '2.0.30': '0d9ba8fe2a14482d15d57c088912b3331f43e45b', '2.0.29': '081223d5d23c42c513db0e53debb7664764c5dcb', '2.0.27': 'b82dfabfb8cb668877b48a71806c7675a9047a5b', '2.0.26': 'ba9768e9ff201f0c7f2c23d38f10088bbfa1af91',
               '2.0.21': '61f1f68991e4ae822e1dfe16f4d9b82daae2ab71',
               '2.0.19': '97f3d551f9bd2c73ad2b90bb91e3a2f3b6fce03c',
               '2.0.18': '3e950e09888ea313a7bb645e7cfcba401de58ec9',
               '2.0.17': 'e5a29e912f4b857d43015bdc19fded854bf8fd45',
               '2.0.10': 'bf007de80d2d3c13f02627a45cd1135a7e488d4f',
               '2.0.9': '8535faff2c73cf6419be7595df1468ce8fa61092',
               '2.0.7': 'b47f3ca4f39ec8021b472378ce2956cc42144400',
               '2.0.4': '1e8fca251099e54a4e58583aecf2da885c96f779',
               '2.0.5': '68c23d9b2db01db0ba8f26d7edcc6c15a75502ab'}
# One allowlist binds the build tooling, host and live server to the same artifacts.
LIVE_KITS: dict[str, dict[str, str]] = json.loads(
    (Path(__file__).resolve().parents[1]/'galpi/onedit/live-kits.json').read_bytes()
)
for live_version, live_pin in LIVE_KITS.items():
    DEV_LINKS[live_version] = live_pin['server']
    DEV_PAIRS[live_version] = live_pin['sdk'], live_pin['runtime']
    DEV_SOURCES[live_version] = live_pin.get('developmentSource') or live_pin['productionSource']
FLAT_HANDOFFS = ('2.0.21', '2.0.26', '2.0.27', '2.0.29', '2.0.30', '2.0.31', '2.0.32', *LIVE_KITS)
MIB = 1024 * 1024
METHODS = {
    'read': 'getCapabilities getState getLayoutReport listTemplates getStyleCatalog captureSelection readSelection releaseSnapshot getOperation',
    'lifecycle': 'prepareDocument commitPreparedDocument openDocument',
    'edit': 'previewEdits discardProposal applyProposal cancelOperation undo redo',
    'save': 'exportDocument acknowledgeSave',
    'targets-v1': 'listTargets pinTarget',
    'release-export-v1': 'releaseExport',
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def number(version):
    require(version in ('2.0.0', '2.0.2') or re.fullmatch(r'1(?:\.(?:0|[1-9][0-9]{0,7})){2}', version), 'unsupported stable Onedit release')
    result = tuple(map(int, version.split('.')))
    require(result >= (1, 5, 0), 'unsupported release')
    return result


def sha(data):
    return hashlib.sha256(data).hexdigest()


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urlsplit(newurl)
        require(u.scheme == 'https' and u.netloc in {
            'release-assets.githubusercontent.com', 'objects.githubusercontent.com'
        }, 'unexpected release redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, limit):
    request = Request(url, headers={'User-Agent': 'Galpi-Onedit-Build', 'Accept-Encoding': 'identity'})
    try:
        with build_opener(ReleaseRedirect()).open(request, timeout=15) as response:
            data = response.read(limit+1)
            require(response.status == 200 and len(data) <= limit, 'invalid download')
            return data
    except (OSError, HTTPException) as err:
        # Do not log a signed redirect URL, or mistake a disk error for an outage.
        raise ConnectionError('GitHub release unavailable') from err


def resolve(fetch, pin, local):
    if pin:
        number(pin)
    # Known versions already have both expected digests. Direct downloads
    # avoid the unauthenticated release API limit on shared build runners.
    if pin in PUBLIC:
        names = (f'onedit-ai-host-sdk-{pin}.tgz', RUNTIME)
        def pinned(name, limit):
            data = fetch(f'{DOWNLOAD}/v{pin}/{name}', limit)
            require(0 < len(data) <= limit, 'asset size limit')
            if name in names:
                require(sha(data) == PUBLIC[pin][names.index(name)], 'release asset digest mismatch')
            return data
        return pin, PUBLIC[pin], names, pinned
    route = 'tags/v'+pin if pin else 'latest'
    release = json.loads(fetch(f'{API}/{route}', MIB))
    tag = release['tag_name']
    require(tag.startswith('v') and not release['draft'] and not release['prerelease']
            and release['html_url'] == f'https://github.com/{REPO}/releases/tag/{tag}', 'untrusted release')
    version = tag[1:]
    number(version)
    require(not pin or version == pin, 'unexpected release version')
    names = (f'onedit-ai-host-sdk-{version}.tgz', RUNTIME)
    base = f'{DOWNLOAD}/{tag}/'
    assets = {}
    for asset in release['assets']:
        name = asset['name']
        if name in (*names, 'SHA256SUMS'):
            require(name not in assets and asset['state']=='uploaded' and asset['browser_download_url']==base+name
                    and re.fullmatch('sha256:[0-9a-f]{64}',asset['digest']), 'unexpected release asset')
            assets[name] = asset
    require(len(assets)==3, 'missing release asset')

    def read(name, limit):
        a = assets[name]
        require(0 < a['size'] <= limit, 'asset size limit')
        data = fetch(base+name, a['size'])
        require(len(data)==a['size'] and 'sha256:'+sha(data)==a['digest'], 'release asset digest mismatch')
        return data

    hashes = tuple(assets[n]['digest'][7:] for n in names)
    require(version not in PUBLIC or hashes == PUBLIC[version], 'bootstrap release changed')
    if local:
        require(hashes == PINS, 'offline import requires the pinned public release')
    return version, hashes, names, read


def member_bytes(archive, item):
    stream = archive.extractfile(item)
    if stream is None:
        raise ValueError("missing release file")
    with stream:
        return stream.read()


def _archive_items(archive, budget):
    for i, item in enumerate(archive):
        # Some tar writers include the root directory and a leading "./".
        # Strip only that prefix. Validate every remaining component.
        if item.name == '.' and item.isdir() and not item.size and i < 4096:
            continue
        path = item.name.removeprefix('./')
        budget -= item.size
        require(i < 4096 and 0 <= item.size and budget >= 0 and len(path) <= 512
                and re.fullmatch(r'[a-zA-Z0-9_.@+/-]+', path)
                and not {'', '.', '..'}.intersection(path.split('/'))
                and (item.isfile() or item.isdir()), 'unsafe release archive')
        yield path, item


def unpack(data, dest, prefix, budget, expected=None):
    """Only regular files in the specified subtree. Never materialize tar links or server scripts."""
    seen = set()
    with tarfile.open(fileobj=io.BytesIO(data), mode='r|gz') as ar:
        for path, item in _archive_items(ar, budget):
            if item.isdir() or not path.startswith(prefix+'/'):
                continue
            name = path[len(prefix)+1:]
            require(name not in seen, 'duplicate archive path')
            seen.add(name)
            blob = member_bytes(ar, item)
            if expected is not None:
                require(sha(blob)==expected.get(name), 'mismatched runtime asset')
            target = dest/name
            target.parent.mkdir(parents=True,exist_ok=True)
            with target.open('xb') as f:
                f.write(blob)
    if expected is not None:
        require(seen == expected.keys(), 'missing runtime asset')
    return seen


def read_workspace_archive(path):
    """Read once so the collaboration kit checked by the caller is the one staged."""
    with path.open('rb') as stream:
        payload = stream.read(96 * MIB + 1)
    require(0 < len(payload) <= 96 * MIB, 'workspace archive size limit')
    return payload


def unpack_local_tree(data, dest, *, compressed=True):
    """Stage a pinned workspace kit or local Git revision under a private test directory."""
    require(not os.path.lexists(dest), 'destination already exists')
    seen = set()
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        root = Path(tmp)
        mode = 'r|gz' if compressed else 'r|'
        with tarfile.open(fileobj=io.BytesIO(data), mode=mode) as archive:
            for path, item in _archive_items(archive, 192 * MIB):
                require(path not in seen, 'duplicate archive path')
                seen.add(path)
                target = root / path
                if item.isdir():
                    require(not item.size, 'invalid archive directory')
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                require(item.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and item.sparse is None,
                        'expected regular archive file')
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open('xb') as output:
                    output.write(member_bytes(archive, item))
                    os.fchmod(output.fileno(), 0o700 if item.mode & 0o100 else 0o600)
        require(seen and not os.path.lexists(dest), 'empty archive or occupied destination')
        root.rename(dest)


def verify_files(folder, manifest):
    for name, expected in manifest.items():
        path = folder/name
        require(path.resolve().is_relative_to(folder.resolve()) and not path.is_symlink() and path.is_file()
                and sha(path.read_bytes()) == expected, 'cached file digest mismatch')


def check_sdk(sdk, version):
    def read(name):
        return json.loads((sdk/name).read_bytes())
    pkg, meta, surface = read('package.json'),read('METADATA.json'),read('schema/surface.json')
    editor = meta['editor']
    manifest = read('sample/editor-runtime.json')
    require(pkg['name']==meta['package']=='onedit-ai-host-sdk' and pkg['version']==meta['version']==version
            and editor['source']==manifest['source']==surface['identity']['source']
            and editor['app']==manifest['app'] and editor['wasm']==manifest['wasm']
            and meta['sample']['editor-runtime.json']==sha((sdk/'sample/editor-runtime.json').read_bytes()),
            'SDK/runtime identity mismatch')
    contract = dict(protocol='onedit-host', transportVersion=2, apiVersion='1.0', contractVersion='onedit-ai/1.0')
    require(meta['protocol']==contract['protocol'] and meta['contractVersion']==contract['contractVersion']
            and all(surface['identity'].get(k)==v for k,v in contract.items())
            and all(surface['methods'].get(name, {}).get('scope')==scope for scope,names in METHODS.items()
                    for name in names.split()), 'unsupported Host API or permission')
    files = manifest['files']
    require('index.html' in files and 'asset-manifest.json' in files and editor['wasm'] in files.values()
            and (sdk/'dist/index.js').is_file() and (sdk/'dist/index.d.ts').is_file(),
            'missing runtime entry')
    return files


def check_pair(path, hashes=None):
    stamp = json.loads((path/'release.json').read_bytes())
    version = stamp['version']
    actual = (stamp['sdk'], stamp['runtime'])
    if version == '2.0.1':
        require(actual == DEV_201, 'unexpected development pair')
    elif version in DEV_PAIRS:
        require(actual == DEV_PAIRS[version], 'unexpected development pair')
    else:
        number(version)
    require((not hashes or hashes==actual) and (version not in PUBLIC or actual==PUBLIC[version]), 'release was replaced')
    sdk = path/'sdk'
    # Keep the small original package. Verify cached files against its own
    # manifest, not against a mutable list beside the extracted code.
    with (path/'sdk.tgz').open('rb') as f:
        archive = f.read(4*MIB+1)
    require(len(archive) <= 4*MIB and sha(archive) == actual[0], 'cached SDK digest mismatch')
    with tarfile.open(fileobj=io.BytesIO(archive), mode='r:gz') as package:
        manifest = member_bytes(package, 'package/MANIFEST.json')
    require(sha(manifest)==stamp['sdkManifest'] and manifest==(sdk/'MANIFEST.json').read_bytes(),
            'SDK manifest mismatch')
    verify_files(sdk, json.loads(manifest))
    files = check_sdk(sdk, version)
    require(sha((sdk/'sample/editor-runtime.json').read_bytes())==stamp['index'], 'runtime manifest mismatch')
    verify_files(path/'runtime', files)
    app = json.loads((path/'runtime/asset-manifest.json').read_bytes())
    require(app['app']==json.loads((sdk/'METADATA.json').read_bytes())['editor']['app'],
            'unexpected browser build')
    return version


def install(tmp, version, hashes, names, read):
    sums = read('SHA256SUMS', 65536).decode('ascii').splitlines()
    for key, val in zip(names,hashes):
        require([l.split() for l in sums if l.split()[-1:]==[key]]==[[val,key]], 'invalid SHA256SUMS')
    sdk = tmp/'sdk'
    package = read(names[0], 4*MIB)
    (tmp/'sdk.tgz').write_bytes(package)
    seen = unpack(package,sdk,'package',16*MIB)
    manifest = (sdk/'MANIFEST.json').read_bytes()
    index = json.loads(manifest)
    require(seen == set(index)|{'MANIFEST.json'}, 'unexpected SDK files')
    verify_files(sdk,index)
    verify_files(sdk/'dist',json.loads((sdk/'SDK-DIST-SHA256.json').read_bytes()))
    files = check_sdk(sdk,version)
    unpack(read(RUNTIME,96*MIB),tmp/'runtime','runtime',192*MIB,files)
    stamp = dict(version=version,sdk=hashes[0],runtime=hashes[1],sdkManifest=sha(manifest),
                 index=sha((sdk/'sample/editor-runtime.json').read_bytes()))
    (tmp/'release.json').write_text(json.dumps(stamp,sort_keys=True)+'\n')
    require(check_pair(tmp, hashes)==version, 'invalid staged pair')


def stage_dev_201(directory, root=ROOT):
    """Validate the handoff's kit/ paths without changing current."""
    names = ('onedit-ai-host-sdk-2.0.1.tgz', RUNTIME)

    def read(name, limit):
        with (directory / (name if name == 'SHA256SUMS' else 'kit/'+name)).open('rb') as stream:
            data = stream.read(limit+1)
        require(len(data) <= limit, 'oversized development asset')
        if name == 'SHA256SUMS':
            return data.replace(b'  kit/', b'  ')
        require(sha(data) == DEV_201[names.index(name)], 'development asset mismatch')
        return data

    return _stage_dev(root, '2.0.1', DEV_201, names, read)


def stage_dev_204(directory, root=ROOT):
    return stage_handoff(directory, '2.0.4', root)


def stage_handoff(directory, version, root=ROOT):
    """Accept only the complete local SDK, runtime and collaboration handoff."""
    flat = version in FLAT_HANDOFFS
    assets = directory if flat else directory/'assets'
    names = (f'onedit-ai-host-sdk-{version}.tgz', RUNTIME)
    expected: dict[str, str] = dict(zip(names, DEV_PAIRS[version], strict=True))
    expected['onedit-link-workspace.tar.gz'] = DEV_LINKS[version]
    if flat:
        pin = json.loads((directory/'PIN.json').read_bytes())
        kit_pin = LIVE_KITS.get(version, {})
        source_key = 'developmentSource' if 'developmentSource' in kit_pin else 'productionSource'
        require(pin.get(source_key) == DEV_SOURCES[version] and pin.get('sdkEditor') == pin.get('app')
                and bool(pin.get('app')) and (not kit_pin or kit_pin['app'] == pin['app']),
                'unexpected development kit')
        pin['source'] = pin[source_key]
    else:
        pin = json.loads((directory/'DEV-PIN.json').read_bytes())
        require(pin['version']==version and pin['artifacts']==expected, 'unexpected development kit')
    sums = (assets/'SHA256SUMS').read_bytes()
    require(sorted(line.split() for line in sums.decode('ascii').splitlines())
            == sorted([value, name] for name,value in expected.items()), 'invalid SHA256SUMS')

    def read(name, limit):
        if name == 'SHA256SUMS':
            return sums
        with (assets/name).open('rb') as stream:
            data = stream.read(limit+1)
        require(len(data)<=limit and sha(data)==expected[name], 'development asset mismatch')
        return data

    read('onedit-link-workspace.tar.gz', 96*MIB)
    return _stage_dev(root, version, DEV_PAIRS[version], names, read, pin)


def _stage_dev(root, version, hashes, names, read, pin=None):
    target = root/'releases'/version
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as td:
        install(Path(td), target.name, hashes, names, read)
        if pin:
            meta = json.loads((Path(td)/'sdk/METADATA.json').read_bytes())['editor']
            require(pin['source']==DEV_SOURCES[version] and meta['source']==pin['app']
                    and all(meta[k]==pin[k] for k in ('app','wasm','ui')), 'development identity mismatch')
            if version in FLAT_HANDOFFS:
                manifest = (Path(td)/'runtime/asset-manifest.json').read_bytes()
                require(sha(manifest) == pin.get('manifest') and
                        len(json.loads(manifest)['files']) == pin.get('assetCount'), 'development manifest mismatch')
        if not target.exists():
            Path(td).rename(target)
    require(not target.is_symlink() and check_pair(target, hashes)==target.name, 'mismatched development kit')
    return target


def verify_build(package, *, fetch=download):
    """Check the exact assembled site against the public release, not a previous site's pin."""
    version, hashes, _, _ = resolve(fetch, '', False)
    pair = package/'.onedit'/'releases'/version
    stamp = (package/'dist'/'onedit.json').read_bytes()
    require(json.loads(stamp)['version'] == version, 'rebuilt chat bundle requires latest public SDK')
    require(not pair.is_symlink() and (pair/'release.json').read_bytes() == stamp and
            check_pair(pair, hashes) == version, 'mismatched packaged editor')
    return version


def sync(root=ROOT, *, pin='', offline=False, directory=None, fetch=download):
    releases = root/'releases'
    releases.mkdir(parents=True,exist_ok=True)
    current = root/'current'
    previous = current.resolve(strict=True) if current.is_symlink() else None
    if previous:
        require(previous.parent==releases.resolve(), 'invalid cache link')
        number(previous.name)
    if pin:
        number(pin)
    if directory:
        def read_local(url, limit):
            name = url.split('/')[-1] if url.startswith(DOWNLOAD+'/') else 'latest.json'
            with (directory/name).open('rb') as f:
                return f.read(limit+1)
        fetch = read_local
    cached = releases/pin if pin else previous
    target = cached
    if not offline and not (pin and cached is not None and cached.exists() and not directory):
        try:
            version, hashes, names, read = resolve(fetch,pin,directory is not None)
            if previous and not pin:
                require(number(version)>=number(previous.name),'refusing automatic downgrade')
            target = releases/version
            if target.exists():
                require(not target.is_symlink() and check_pair(target,hashes)==version,
                        'release directory mismatch')
            else:
                with tempfile.TemporaryDirectory(dir=releases) as td:
                    install(Path(td), version, hashes, names, read)
                    Path(td).rename(target)
        except ConnectionError:
            if directory or not cached or not cached.exists():
                raise
            print('Onedit download unavailable. Checking the local release.',file=sys.stderr)
            return sync(root, pin=pin, offline=True)
    else:
        if target is None:
            raise ValueError('no verified local release')
        require(target.is_dir() and not target.is_symlink(), 'no verified local release')
        require(check_pair(target)==target.name, 'wrong cached version')
    if target.resolve() != previous:
        with tempfile.TemporaryDirectory(dir=root) as td:
            link = Path(td)/'current'
            link.symlink_to(Path('releases')/target.name)
            link.replace(current)
    print(f'Onedit SDK + editor {target.name} verified')
    return target


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',nargs='?',type=Path,help='offline bootstrap bundle with SHA256SUMS (latest.json also required unless pinned to 1.8.0, 2.0.0 or 2.0.2)')
    parser.add_argument('--version',default=os.getenv('GALPI_ONEDIT_VERSION',''))
    parser.add_argument('--offline',action='store_true',default=os.getenv('GALPI_ONEDIT_OFFLINE')=='1'
                        or os.getenv('npm_config_offline')=='true')
    parser.add_argument('--verify-build', type=Path, help='verify a packaged site against the latest public release without changing the cache')
    dev = parser.add_mutually_exclusive_group()
    for version in LIVE_KITS:
        base, _, variant = version.partition('-')
        suffix = '-' + variant.replace('.', '-') if variant else ''
        dev.add_argument('--dev-'+''.join(base.split('.')[:2])+base.split('.')[-1].zfill(2)+suffix, dest='live', metavar='KIT',
                         type=lambda path, v=version: (Path(path), v),
                         help=f'verify the paired Onedit {version} kit')
    dev.add_argument('--dev-232', type=Path, help='verify the 2.0.32 isolated handoff')
    dev.add_argument('--dev-231', type=Path, help='verify the 2.0.31 isolated handoff')
    dev.add_argument('--dev-230', type=Path, help='verify the 2.0.30 isolated handoff')
    dev.add_argument('--dev-229', type=Path, help='verify the 2.0.29 isolated handoff')
    dev.add_argument('--dev-227', type=Path, help='verify the 2.0.27 isolated handoff')
    dev.add_argument('--dev-226', type=Path, help='verify the 2.0.26 isolated handoff')
    dev.add_argument('--dev-221', type=Path, help='verify the 2.0.21 isolated handoff')
    dev.add_argument('--dev-219', type=Path, help='verify the 2.0.19 isolated handoff')
    dev.add_argument('--dev-218', type=Path, help='verify the 2.0.18 isolated handoff')
    dev.add_argument('--dev-217', type=Path, help='verify the 2.0.17 isolated handoff')
    dev.add_argument('--dev-210', type=Path, help='verify the 2.0.10 isolated handoff')
    dev.add_argument('--dev-209', type=Path, help='verify the 2.0.9 isolated handoff')
    dev.add_argument('--dev-207', type=Path, help='verify the 2.0.7 isolated handoff')
    dev.add_argument('--dev-205', type=Path, help='verify the 2.0.5 development handoff without changing current')
    dev.add_argument('--dev-204', type=Path, help='verify DEV-PIN.json and assets/ together without changing current')
    dev.add_argument('--dev-201', type=Path, help='stage only the pinned A handoff in an isolated directory')
    args=parser.parse_args()
    try:
        if args.live:
            print('Verified paired kit', stage_handoff(*args.live))
        elif args.dev_232:
            print('Verified development kit', stage_handoff(args.dev_232, '2.0.32'))
        elif args.dev_231:
            print('Verified development kit', stage_handoff(args.dev_231, '2.0.31'))
        elif args.dev_230:
            print('Verified development kit', stage_handoff(args.dev_230, '2.0.30'))
        elif args.dev_229:
            print('Verified development kit', stage_handoff(args.dev_229, '2.0.29'))
        elif args.dev_227:
            print('Verified development kit', stage_handoff(args.dev_227, '2.0.27'))
        elif args.dev_226:
            print('Verified development kit', stage_handoff(args.dev_226, '2.0.26'))
        elif args.dev_221:
            print('Verified development kit', stage_handoff(args.dev_221, '2.0.21'))
        elif args.dev_219:
            print('Verified development kit', stage_handoff(args.dev_219, '2.0.19'))
        elif args.dev_218:
            print('Verified development kit', stage_handoff(args.dev_218, '2.0.18'))
        elif args.dev_217:
            print('Verified development kit', stage_handoff(args.dev_217, '2.0.17'))
        elif args.dev_210:
            print('Verified development kit', stage_handoff(args.dev_210, '2.0.10'))
        elif args.dev_209:
            print('Verified development kit', stage_handoff(args.dev_209, '2.0.9'))
        elif args.dev_207:
            print('Verified development kit', stage_handoff(args.dev_207, '2.0.7'))
        elif args.dev_205:
            print('Verified development kit', stage_handoff(args.dev_205, '2.0.5'))
        elif args.dev_204:
            print('Verified development kit', stage_dev_204(args.dev_204))
        elif args.dev_201:
            print('Verified development kit', stage_dev_201(args.dev_201))
        elif args.verify_build:
            print('Verified public Onedit build', verify_build(args.verify_build))
        else:
            sync(pin=args.version,offline=args.offline and not args.directory,directory=args.directory)
    except (ValueError, TypeError, KeyError, OSError, tarfile.TarError, EOFError) as e:
        raise SystemExit('Onedit update stopped: '+(str(e) if type(e) is ValueError else type(e).__name__)) from None
