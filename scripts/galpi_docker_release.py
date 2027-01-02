"""Build one test-only offline ZIP from the current local commit. Never deploy or push."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import signal
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

if __package__:
    from .galpi_docker_bundle import archive_file, checksum, digest
else:
    from galpi_docker_bundle import archive_file, checksum, digest

ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def select_kit(kit, pins):
    sdks = list(kit.glob("onedit-ai-host-sdk-*.tgz"))
    require(len(sdks) == 1, "expected exactly one local SDK archive")
    version = sdks[0].name.removeprefix("onedit-ai-host-sdk-").removesuffix(".tgz")
    require(re.fullmatch(r"\d+\.\d+\.\d+(?:-galpi\.\d+)?", version) and version in pins,
            "unrecognized Onedit kit")
    return version


def make_zip(folder, path):
    files = {}
    for source in sorted(folder.rglob("*")):
        name = source.relative_to(folder).as_posix()
        require(not source.is_symlink() and not any(c in name for c in "\r\n\\"), "unsafe path")
        if source.is_file():
            files[name] = checksum(source)
    sums = folder / "SHA256SUMS"
    with sums.open("x") as out:
        for name, sha in files.items():
            out.write(f"{sha}  {name}\n")
    files[sums.name] = checksum(sums)
    with archive_file(path, "xb") as raw, zipfile.ZipFile(raw, "w") as archive:
        for name in files:
            mode = zipfile.ZIP_STORED if name.endswith(".tar") else zipfile.ZIP_DEFLATED
            meta = zipfile.ZipInfo.from_file(folder / name, name)
            meta.compress_type = mode
            with archive_file(folder / name) as src, archive.open(meta, "w") as dest:
                shutil.copyfileobj(src, dest, 1024**2)
    with archive_file(path) as raw, zipfile.ZipFile(raw) as archive:
        require(archive.namelist() == list(files), "unexpected ZIP contents")
        for name, sha in files.items():
            with archive.open(name) as stream:
                require(digest(stream) == sha, "ZIP checksum mismatch")
    return checksum(path)


def build_frontend(run, kit, editor, forms, src, evidence):
    py = sys.executable
    run(py, "scripts/galpi_release.py", "check")
    run(py, "-c", "from scripts.stage_onedit import stage_handoff; from pathlib import Path; "
        "import sys; stage_handoff(Path(sys.argv[1]),sys.argv[2])", kit, editor)
    (src / ".onedit/current").symlink_to("releases/" + editor)
    run(py, "scripts/form_lab/bundle.py", "--install", forms)
    run("npm", "ci", "--offline", "--ignore-scripts", "--no-audit", "--no-fund")
    run("node_modules/.bin/tsc", "--noEmit")
    run("node_modules/.bin/tsc", "-p", "scripts/form_lab", "--noEmit")
    run("node_modules/.bin/vite", "build", "--base", "/work/")
    run(py, "scripts/form_lab/bundle.py", "--check-dist", "dist/forms")
    run(py, "scripts/inventory.py")
    with (evidence / "web-lock.cdx.json").open("xb") as out:
        run("npm", "sbom", "--offline", "--package-lock-only", "--sbom-format", "cyclonedx", stdout=out)
    shutil.copyfile(src / "output/qa/npm-licenses.json", evidence / "npm-licenses.json")
    for name in ("release.json", "runtime/SBOM.cdx.json", "runtime/LICENSE",
                 "runtime/THIRD_PARTY_CORE_NOTICE.md", "runtime/THIRD_PARTY_NOTICES.md",
                 "runtime/licenses", "sdk/LICENSE", "sdk/NOTICE"):
        orig, dest = src / ".onedit/current" / name, evidence / "onedit" / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        if orig.is_dir():
            shutil.copytree(orig, dest)
        else:
            shutil.copyfile(orig, dest)


def package(args, tmp, rev):
    src, transfer = tmp / "src", tmp / "transfer"
    src.mkdir()
    evidence = transfer / "evidence"
    evidence.mkdir(parents=True)
    # The tree, including the checker and Dockerfiles, comes from one commit.
    with (tmp / "source.tar").open("w+b") as out:
        subprocess.run(["git", "archive", rev], cwd=ROOT, stdout=out, check=True)
        out.seek(0)
        with tarfile.open(fileobj=out) as archive:
            archive.extractall(src, filter="data")
    version = json.loads((src / "package.json").read_bytes())["version"]
    require(re.fullmatch(r"\d+\.\d+\.\d+", version), "invalid release version")
    pins = json.loads((src / "galpi/onedit/live-kits.json").read_bytes())
    editor = select_kit(args.kit, pins)
    name = f"galpi-{version}-onedit-{editor}-test-linux-amd64-{rev[:12]}"
    output = args.output / (name + ".zip")
    sidecar = output.with_suffix(".zip.sha256")
    require(not any(os.path.lexists(f) for f in (output, sidecar)), "output already exists")
    env = {k: os.environ[k] for k in ("HOME", "PATH", "XDG_RUNTIME_DIR") if k in os.environ}
    env.update(TMPDIR=str(tmp), GALPI_ONEDIT_DEV_KIT=editor, GALPI_ONEDIT_OFFLINE="1",
               GALPI_TOOL_BUNDLES="0", PYTHONDONTWRITEBYTECODE="1", npm_config_offline="true",
               npm_config_update_notifier="false", NODE_OPTIONS="--max-old-space-size=1560",
               SYFT_CHECK_FOR_APP_UPDATE="false", GOMEMLIMIT="512MiB", GOMAXPROCS="2")
    if args.npm_cache:
        env["npm_config_cache"] = str(args.npm_cache)

    def run(*cmd, stdout=None):
        subprocess.run(cmd, env=env, cwd=src, stdout=stdout, check=True)

    def read(*cmd):
        return subprocess.check_output(cmd, env=env, cwd=src, text=True).strip()

    def image(ref):
        label = "{{.Os}}/{{.Architecture}} {{.Id}}"
        meta = read("docker", "image", "inspect", "-f", label, "--", ref)
        require(re.fullmatch(r"linux/amd64 sha256:[0-9a-f]{64}", meta), "need local linux/amd64")
        return meta.split()[1]

    require(not os.getenv("DOCKER_HOST") and not os.getenv("DOCKER_CONTEXT")
            and read("docker", "context", "show") == "default", "use a local default Docker engine")
    proxy, db = image(args.proxy_image), image(args.db_image)
    build_frontend(run, args.kit, editor, args.forms, src, evidence)
    # Inspect the actual application tree and Docker helpers, excluding test fixtures.
    scan = tmp / "inputs"
    for path in ("galpi", "dist", "deploy/compose"):
        shutil.copytree(src / path, scan / path)
    for path in [src / ".gitleaks.toml", src / "Dockerfile", *src.glob("scripts/galpi_docker*.py"),
                 src / "scripts/galpi_connectors_upgrade.sql", src / "docs/CONNECTORS.md",
                 src / "docs/CONNECTOR-TOOLS.md"]:
        shutil.copyfile(path, scan / path.name)
    run("gitleaks", "dir", "--redact", "--no-banner", "--config", ".gitleaks.toml", scan)
    tag = f"{version}-{rev[:12]}-{secrets.token_hex(5)}"
    app, link = "galpi-test:" + tag, "galpi-link-test:" + tag
    run("docker", "build", "--pull=false", "--build-arg", "ONEDIT_VERSION=" + editor,
        "--label", "org.opencontainers.image.version=" + version,
        "--label", "org.opencontainers.image.revision=" + rev, "-t", app, ".")
    run(sys.executable, "-m", "scripts.galpi_docker_link", "--kit", args.kit,
        "--version", editor, "--image", link, "--base", app)
    app_id, link_id = image(app), image(link)
    label = '{{index .Config.Labels "io.galpi.link.sha256"}}'
    require(read("docker", "image", "inspect", "-f", label, link_id) == pins[editor]["server"],
            "mismatched Link image")
    run(sys.executable, "scripts/galpi_docker_document.py", "--image", app_id, "compile")
    checker = "scripts/galpi_docker_bundle.py"
    bundle = transfer / (name + ".tar")
    run(sys.executable, checker, "pack", "--revision", rev, "--output", bundle, "--documents",
        "--image", app_id, "--link-image", link_id, "--proxy-image", proxy, "--db-image", db)
    sha = checksum(bundle)
    manifest = json.loads(read(sys.executable, checker, "verify", "--bundle", bundle, "--sha256", sha))
    require(manifest["revision"] == rev and manifest["images"] == {
        "galpi": app_id, "galpi-link": link_id, "galpi-proxy": proxy, "galpi-db": db},
        "unexpected image provenance")
    for path in (checker, "LICENSE.md", "deploy/compose/README.md",
                 "scripts/galpi_connectors_upgrade.sql", "galpi/connectors.sql",
                 "docs/CONNECTORS.md", "docs/CONNECTOR-TOOLS.md"):
        shutil.copyfile(src / path, transfer / Path(path).name)
    with archive_file(bundle) as raw, tarfile.open(fileobj=raw, mode="r:") as archive:
        for key in manifest["images"]:
            print("Inventory", key, flush=True)
            saved = src / (key + ".tar")
            image_tar = archive.extractfile(saved.name)
            if image_tar is None:
                raise ValueError("missing image data")
            with image_tar, archive_file(saved, "xb") as out:
                shutil.copyfileobj(image_tar, out, 1024**2)
            report = evidence / (key + ".cdx.json")
            run("syft", "scan", "docker-archive:" + saved.name, "--quiet", "--parallelism", "1",
                "-o", "cyclonedx-json=" + str(report))
            require(json.loads(report.read_bytes()).get("components"), "empty SBOM")
            if args.trivy_cache:
                run("trivy", "image", "--cache-dir", args.trivy_cache, "--offline-scan",
                    "--skip-db-update", "--skip-java-db-update", "--skip-version-check",
                    "--scanners", "vuln", "--severity", "HIGH,CRITICAL", "--format", "json",
                    "--output", evidence / (key + ".trivy.json"), "--input", saved)
            saved.unlink()
    provenance = dict(test_only=True, version=version, onedit=editor, revision=rev, bundle_sha256=sha,
                      secret_scan="application, web build, Docker helpers, evidence",
                      trivy="offline report" if args.trivy_cache else "NOT_RUN", manifest=manifest)
    (evidence / "build.json").write_text(json.dumps(provenance, indent=2) + "\n")
    run("gitleaks", "dir", "--no-banner", "--redact", evidence)
    result = tmp / output.name
    approved = make_zip(transfer, result)
    receipt = tmp / sidecar.name
    receipt.write_text(f"{approved}  {output.name}\n")
    os.link(result, output)
    os.link(receipt, sidecar)
    print("TEST ZIP", output, approved, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("kit", "forms", "output", "npm-cache", "trivy-cache"):
        parser.add_argument("--" + key, type=lambda x: Path(x).resolve(), required="cache" not in key)
    for key in ("proxy-image", "db-image"):
        parser.add_argument("--" + key, required=True)
    args = parser.parse_args()
    def stop(signum, frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    os.umask(0o077)
    rev = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    subprocess.run(["git", "diff", "--quiet", rev, "--"], cwd=ROOT, check=True)
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output, prefix=".build-") as tmp:
        package(args, Path(tmp), rev)


if __name__ == "__main__":
    main()
