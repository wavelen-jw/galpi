"""Prepare the local form worker. Network access is an explicit build step only."""
import argparse
import ast
import gzip
from hashlib import sha256
from io import BytesIO
import json
import os
import re
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from urllib.request import HTTPRedirectHandler, build_opener
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[2]
STAGING = ROOT / "output/form-lab/browser-static"
LOCK = json.loads(Path(__file__).with_name("runtime.lock.json").read_bytes())
VERSION = LOCK["version"]
VENDOR = ROOT / "output/form-lab/vendor" / ("pyodide-" + VERSION)
SOURCE = f"https://cdn.jsdelivr.net/pyodide/v{VERSION}/full/"
MAX_FILE = 32 * 1024**2
COMPRESSED = (".js", ".mjs", ".wasm", ".json")
PINNED = dict(LOCK["runtime"])
for package in LOCK["packages"].values():
    PINNED[package["file_name"]] = package["sha256"]

# Reuse the document algorithms only. Do not distribute server storage, sharing,
# session, conversion subprocesses, or auth modules to a public browser.
MODULES = "body_tables footer_group form_color form_check form_guide form_scope layout_map layout_preview placement press_layout raster repeat_rows share_form static_fields template_fill template_xml variable_body".split()
LAB = "document flow local_document pictures recipient".split()
OMIT = {
    "layout_preview": {"preview"},
    "layout_map": {"read_source", "inspect", "validate"},
    "template_fill": {"build", "download"},
}


def source(path):
    tree = ast.parse((ROOT / path).read_text())
    omit = OMIT.get(Path(path).stem, set())
    body = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in omit:
            continue
        if isinstance(node, ast.ImportFrom):
            if node.module == "templates":
                continue
            node.names = [x for x in node.names if x.name not in
                          {"Response", "weekly", "record", "ident", "sha", "exact", "ms"}]
            if not node.names:
                continue
        body.append(node)
    tree.body = body
    return ast.unparse(tree)


def definitions(path, names):
    tree = ast.parse((ROOT / path).read_text())
    nodes = {n.name:n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    nodes.update({n.targets[0].id:n for n in tree.body if isinstance(n, ast.Assign)
                  and isinstance(n.targets[0], ast.Name)})
    return "\n".join(ast.unparse(nodes[k]) for k in names)


def archive():
    files = {"galpi/__init__.py":"", "galpi/onedit/__init__.py":"", "galpi/backend/__init__.py":"",
             "scripts/__init__.py":"", "scripts/form_lab/__init__.py":"",
             "fastapi.py": """class HTTPException(Exception):
    def __init__(self, status_code, detail):
        self.status_code, self.detail = status_code, detail
        super().__init__(detail)
""",
             "galpi/onedit/reading.py": "from pathlib import Path\nBLANK = Path(__file__).with_name('blank-1.8.0.hwpx')",
             "galpi/onedit/policy.py": "from fastapi import HTTPException\nfrom galpi.backend.store import digest\nimport hashlib,json\n" +
                 definitions("galpi/onedit/policy.py", ["check","fingerprint"]),
             "galpi/plugin_privacy.py": "import re\n" + definitions("galpi/plugin_privacy.py", ["CONTACT"]),
             "galpi/backend/store.py": "import hashlib,json\n" + definitions("galpi/backend/store.py", ["digest","dump"])}
    files["galpi/onedit/agent_body.py"] = (
        "import lxml.etree as et\nfrom .body_tables import _HP, _HC\n" +
        definitions("galpi/onedit/agent_body.py", ["_insert_picture"]))
    for prefix, names in (("galpi/", ["form_analysis", "form_reply", "form_packet", "form_portable"]), ("galpi/onedit/", MODULES), ("scripts/form_lab/", LAB)):
        for mod in names:
            filename = prefix + mod + ".py"
            files[filename] = source(filename)
    # Reuse the server's exact structure budgets, without its OCR, filesystem
    # or process dependencies. Pyodide ships ElementTree, not defusedxml.
    files["galpi/backend/extraction.py"] = (
        "from dataclasses import dataclass\nfrom xml.etree.ElementTree import XMLParser, TreeBuilder, ParseError\n" +
        definitions("galpi/backend/extraction.py", [
            "MAX_XML", "MAX_XML_TOTAL", "MAX_XML_NODES", "MAX_XML_ATTRIBUTES",
            "MAX_XML_NAMESPACES", "MAX_XML_TEXT_EVENTS", "ExtractionLimit",
            "_XmlBudget", "_BoundedTree",
        ]) + """
class _NoDTD(_BoundedTree):
    def doctype(self, name, pubid, system):
        raise ValueError("invalid_document_xml")

def validate_xml(data):
    if len(data) > MAX_XML:
        raise ExtractionLimit("xml_size_limit")
    if bytes(1) in data:
        raise ValueError("unsupported_xml_declaration")
    parser = XMLParser(target=_NoDTD(_XmlBudget(), build=False))
    try:
        for offset in range(0, len(data), 65536):
            parser.feed(data[offset:offset + 65536])
        parser.close()
    except (ParseError, LookupError) as exc:
        raise ValueError("invalid_document_xml") from exc
""")
    result = BytesIO()
    with ZipFile(result, "w") as z:
        for name, code in files.items():
            # Compiling each file alone misses imports left out of forms.zip.
            tree = ast.parse(code, filename=name)
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.level and node.module:
                    path = Path(name).parents[node.level - 1] / (node.module.replace(".", "/") + ".py")
                    if path.as_posix() not in files:
                        raise ValueError(f"Missing form dependency: {name} -> {path}")
            compile(tree, name, "exec")
            z.writestr(ZipInfo(name), code, compress_type=ZIP_DEFLATED)
        blank = "galpi/onedit/blank-1.8.0.hwpx"
        z.writestr(ZipInfo(blank), (ROOT / blank).read_bytes())
    return result.getvalue()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def urlopen(url, timeout):
    return build_opener(NoRedirect()).open(url, timeout=timeout)


def verified(name, expected, fetch=False, *, folder=None):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name):
        raise SystemExit("Invalid filename in form runtime lock")
    path = (VENDOR if folder is None else folder) / name
    if fetch and not path.exists() and not path.is_symlink():
        try:
            with urlopen(SOURCE + name, timeout=60) as response:
                data = response.read(MAX_FILE + 1)
        except OSError:
            raise SystemExit(f"Could not fetch {name}. Check the build network or use make forms-runtime-install.") from None
        if len(data) > MAX_FILE or sha256(data).hexdigest() != expected:
            raise SystemExit(f"Invalid runtime download: {name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    if (path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_FILE
            or sha256(path.read_bytes()).hexdigest() != expected):
        raise SystemExit(f"Missing or changed {name}. Run make forms-runtime-install FORMS_RUNTIME_DIR=... "
                         "or make forms-runtime-fetch on an approved build network.")
    return path


def runtime(fetch=False, *, folder=None):
    if fetch:
        prepare()
    paths = {name: verified(name, checksum, folder=folder) for name, checksum in PINNED.items()}
    packages = json.loads(paths["pyodide-lock.json"].read_bytes())["packages"]
    for key in ("pillow", "lxml"):
        entry = packages.get(key, {})
        pin = LOCK["packages"][key]
        if entry.get("depends") != [] or any(entry.get(k) != v for k, v in pin.items()):
            raise SystemExit(f"Check {key} and its dependencies against the Pyodide lock")
    return paths


def prepare(source=None):
    """Check every file before replacing anything. Never copy unrelated files."""
    if VENDOR.is_symlink():
        raise SystemExit("Expected a local runtime directory")
    VENDOR.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=VENDOR.parent) as directory:
        stage = Path(directory)
        if source is not None:
            for name, path in runtime(folder=source).items():
                shutil.copyfile(path, stage/name)
        else:
            for name, checksum in PINNED.items():
                path = VENDOR/name
                if (path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_FILE
                        and sha256(path.read_bytes()).hexdigest() == checksum):
                    shutil.copyfile(path, stage/name)
                else:
                    verified(name, checksum, True, folder=stage)
        staged = runtime(folder=stage)
        VENDOR.mkdir(exist_ok=True)
        for name, path in staged.items():
            path.replace(VENDOR/name)


def _kit():
    version = os.getenv("GALPI_ONEDIT_DEV_KIT")
    return ROOT/".onedit/releases"/version if version else ROOT/".onedit/current"


def _engine(kit):
    paths = {}
    for asset, suffix in (("js", "rhwp.js"), ("wasm", "rhwp_bg.wasm")):
        path, = (kit/"runtime/assets").glob("*-"+suffix)
        if path.name != sha256(path.read_bytes()).hexdigest()+"-"+suffix:
            raise ValueError("Onedit kit asset mismatch")
        paths[asset] = path
    return paths


def _stamp(code, engine):
    return sha256(code + json.dumps([engine, PINNED], sort_keys=True).encode()).hexdigest()


def check_entry(folder, stamp, engine):
    # The worker is lazy-loaded. An intact static runtime alone doesn't
    # guarantee that the browser can reach it or uses the same editor.
    def asset(parent, pattern, references):
        files = list(parent.glob(pattern))
        if len(files) != 1 or not files[0].is_file() or files[0].is_symlink():
            raise SystemExit(f"Missing or ambiguous form asset: {pattern}")
        path = files[0]
        if path.name not in references or not path.stat().st_size:
            raise SystemExit(f"Unlinked or empty form asset: {path.name}")
        return path.read_text()

    index = (folder / "index.html").read_text()
    assets = folder / "assets"
    main = asset(assets, "index-*.js", index)
    asset(assets, "index-*.css", index)
    asset(assets, "submissionEditor-*.js", main)
    worker = asset(assets, "worker-*.js", main)
    if not all(value in worker for value in (stamp, *engine.values())):
        raise SystemExit("Form worker runtime mismatch")


def check_distribution(folder, *, kit=None):
    versions = list((folder / "local").glob("*"))
    if len(versions) != 1 or not (folder / "index.html").is_file():
        raise SystemExit("Expected one built form runtime and index.html")
    stage = versions[0]
    paths = runtime(folder=stage)
    code = archive()
    verified("forms.zip", sha256(code).hexdigest(), folder=stage)
    if kit is not None:
        engine = {}
        for key, source_file in _engine(kit).items():
            name = source_file.name
            engine[key] = name
            paths[name] = verified(name, name.split("-")[0], folder=stage)
        stamp = _stamp(code, engine)
        if stage.name != stamp:
            raise SystemExit("Form runtime directory mismatch")
        check_entry(folder, stamp, engine)
    for name, path in paths.items():
        if name.endswith(COMPRESSED):
            compressed = stage / (name + ".gz")
            if compressed.is_symlink() or not compressed.is_file():
                raise SystemExit(f"Missing compressed form runtime: {name}")
            with gzip.open(compressed, "rb") as stream:
                if stream.read(path.stat().st_size + 1) != path.read_bytes():
                    raise SystemExit(f"Invalid compressed form runtime: {name}")


def build(fetch=False):
    paths = runtime(fetch)
    engine = {}
    for key, path in _engine(_kit()).items():
        engine[key] = path.name
        paths[path.name] = path
    code = archive()
    stamp = _stamp(code, engine)
    dest = STAGING/stamp/"local"/stamp
    dest.mkdir(parents=True, exist_ok=True)
    for name, path in paths.items():
        target = dest/name
        if not target.exists() or target.read_bytes() != path.read_bytes():
            shutil.copyfile(path, target)
        if name.endswith(COMPRESSED):
            (dest/(name+".gz")).write_bytes(gzip.compress(path.read_bytes(), compresslevel=6, mtime=0))
    (dest/"forms.zip").write_bytes(code)
    return dict(stamp=stamp, **engine)


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    action = args.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="Verify the offline runtime without building")
    action.add_argument("--check-dist", type=Path, help="Verify the built forms directory")
    action.add_argument("--install", type=Path, help="Verify and copy the runtime from an offline directory")
    action.add_argument("--prepare", action="store_true", help="Prepare the runtime only, with explicit downloads")
    action.add_argument("--fetch", action="store_true", help="Prepare the runtime online and build the worker")
    options = args.parse_args()
    if options.check_dist:
        check_distribution(options.check_dist, kit=_kit())
    elif options.install or options.prepare or options.check:
        if not options.check:
            prepare(options.install)
        runtime()
        print(f"Verified {len(PINNED)} form runtime files in {VENDOR}")
    else:
        print(json.dumps(build(options.fetch)))
