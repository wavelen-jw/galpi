"""Prepare the local form worker. Network access is an explicit build step only."""
import argparse
import ast
import gzip
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[2]
STAGING = ROOT / "output/form-lab/browser-static"
VERSION = "0.28.3"
VENDOR = ROOT / "output/form-lab/vendor" / ("pyodide-" + VERSION)
SOURCE = f"https://cdn.jsdelivr.net/pyodide/v{VERSION}/full/"
PINNED = {
    "pyodide.mjs": "635a6da3218fe4e5668da595acfe8b5ce77453d597d602f19a423dd250653441",
    "pyodide.asm.js": "b22e5831eade9ff10e6fe2c811c68688cd91f10154377b4f80debcf5bafa1e56",
    "pyodide.asm.wasm": "5effb6a1a6cc4a1a85bec4622701aa797c031e1de923cbbaf2ad47abdc4ab325",
    "python_stdlib.zip": "71fee17f88a6260ec8c9c7c063533ee59c021fdc88a1ce76247378d3c4a35f4c",
    "pyodide-lock.json": "f6e6f42f451f42affbbcddb00e8c9a3278dcbf399f57aab9f3f568839a7ff4a6",
}
# Reuse the document algorithms only. Do not distribute server storage, sharing,
# session, conversion subprocesses, or auth modules to a public browser.
MODULES = "body_tables footer_group form_color form_check form_guide form_scope layout_map layout_preview placement press_layout raster repeat_rows share_form static_fields template_fill variable_body".split()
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
    nodes = {n.name:n for n in tree.body if isinstance(n, ast.FunctionDef)}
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
    result = BytesIO()
    with ZipFile(result, "w") as z:
        for name, code in files.items():
            compile(code, name, "exec")
            z.writestr(ZipInfo(name), code, compress_type=ZIP_DEFLATED)
        blank = "galpi/onedit/blank-1.8.0.hwpx"
        z.writestr(ZipInfo(blank), (ROOT / blank).read_bytes())
    return result.getvalue()


def runtime(fetch):
    pins = dict(PINNED)
    for name, checksum in list(pins.items()):
        yield name, verified(name, checksum, fetch)
    lock = json.loads((VENDOR/"pyodide-lock.json").read_bytes())
    for key in ("pillow", "lxml"):
        package = lock["packages"][key]
        if package["depends"]:
            raise ValueError("Check new package dependencies before upgrading")
        name = package["file_name"]
        yield name, verified(name, package["sha256"], fetch)


def verified(name, expected, fetch):
    path = VENDOR/name
    if fetch and not path.exists():
        with urlopen(SOURCE + name, timeout=60) as response:
            data = response.read(32*1024**2)
        if sha256(data).hexdigest() != expected:
            raise ValueError(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    if not path.is_file() or sha256(path.read_bytes()).hexdigest() != expected:
        raise SystemExit(f"Missing or changed {name}. Run python3 scripts/form_lab/bundle.py --fetch or copy verified {VENDOR}/")
    return path


def build(fetch=False):
    paths = dict(runtime(fetch))
    engine = {}
    version = os.getenv("GALPI_ONEDIT_DEV_KIT")
    kit = ROOT/".onedit/releases"/version if version else ROOT/".onedit/current"
    for asset, suffix in (("js","rhwp.js"),("wasm","rhwp_bg.wasm")):
        path, = (kit/"runtime/assets").glob("*-"+suffix)
        if path.name != sha256(path.read_bytes()).hexdigest()+"-"+suffix:
            raise ValueError("Onedit kit asset mismatch")
        engine[asset] = path.name
        paths[path.name] = path
    code = archive()
    stamp = sha256(code + json.dumps([engine,PINNED], sort_keys=True).encode()).hexdigest()
    dest = STAGING/stamp/"local"/stamp
    dest.mkdir(parents=True, exist_ok=True)
    for name, path in paths.items():
        target = dest/name
        if not target.exists() or target.read_bytes() != path.read_bytes():
            shutil.copyfile(path, target)
        if name.endswith((".js",".mjs",".wasm",".json")):
            (dest/(name+".gz")).write_bytes(gzip.compress(path.read_bytes(), compresslevel=6, mtime=0))
    (dest/"forms.zip").write_bytes(code)
    return dict(stamp=stamp, **engine)


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--fetch", action="store_true", help="Download missing pinned runtime files for offline builds")
    print(json.dumps(build(args.parse_args().fetch)))
