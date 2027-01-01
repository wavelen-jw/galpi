"""Transfer local images and selected deployment files. No registry or Compose access."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FILES = {
    "galpi_docker_bundle.py": "scripts/galpi_docker_bundle.py",
    "LICENSE.md": "LICENSE.md",
    **{name: "deploy/compose/" + name for name in ("compose.yaml", "README.md", "haproxy.cfg")},
}
IMAGES = {"galpi": "GALPI_IMAGE", "galpi-proxy": "GALPI_PROXY_IMAGE"}
PROFILE_IMAGES = {
    "db": {"galpi-db": "GALPI_DB_IMAGE"},
    "link": {"galpi-link": "GALPI_LINK_IMAGE"},
    "documents": {},
}
PROFILE_FILES = {
    "db": ("deploy/compose/db.yaml", "deploy/compose/DB.md", "scripts/galpi_docker_db.py"),
    "link": ("deploy/compose/link.yaml", "deploy/compose/link-web.py", "deploy/compose/link.md"),
    "documents": (
        "deploy/compose/document-embed.yaml", "deploy/compose/document-ocr.yaml",
        "deploy/compose/document-report.yaml", "deploy/compose/document.md",
        "scripts/galpi_docker_document.py", "docs/ocr-models.sha256",
    ),
}
BIND_FILES = {"haproxy.cfg", "link-web.py", "ocr-models.sha256"}
FORMAT = "galpi-docker-v1"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def layout(profiles):
    # All paths and variable names come from this checker, never from the archive.
    files, images = FILES.copy(), IMAGES.copy()
    for profile in profiles:
        files.update({Path(path).name: path for path in PROFILE_FILES[profile]})
        images.update(PROFILE_IMAGES[profile])
    return files, images


ALL_FILES, ALL_IMAGES = layout(PROFILE_FILES)
ARCHIVES = {name + ".tar" for name in ALL_IMAGES}
MEMBERS = set(ALL_FILES) | ARCHIVES | {"manifest.json"}


def unique_fields(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate bundle manifest field")
    return result


def digest(stream):
    sha = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        sha.update(block)
    return sha.hexdigest()


def checksum(path):
    with path.open("rb") as stream:
        return digest(stream)


def docker(*args):
    return subprocess.run(["docker", "image", *args], check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True).stdout.strip()


def inspect(reference, revision):
    image_id = docker("inspect", "--format", "{{.Id}}", "--", reference)
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", image_id), "invalid image ID")
    if revision:
        label = '{{index .Config.Labels "org.opencontainers.image.revision"}}'
        require(docker("inspect", "--format", label, image_id) == revision, "image revision mismatch")
    return image_id


def check_untagged(path, expected_id):
    # Save by full ID. Refuse tags in both Docker and OCI metadata before loading
    # anything, so docker load cannot silently move an existing deployment tag.
    with tarfile.open(path, "r:") as archive:
        seen = set()
        identities = set()
        for member in archive:
            name = member.name.removeprefix("./")
            require(member.isdir() or member.isfile(), "unexpected image member")
            require(not name.startswith("/") and ".." not in name.split("/"), "invalid image path")
            if name not in ("manifest.json", "repositories", "index.json"):
                continue
            require(name not in seen and member.isfile() and member.size <= 2**20, "invalid image metadata")
            seen.add(name)
            data = json.load(archive.extractfile(member))
            if name == "manifest.json":
                require(isinstance(data, list) and len(data) == 1 and not data[0].get("RepoTags"),
                        "expected a single untagged image")
                # Classic image stores identify the config, containerd identifies the index.
                config = Path(data[0].get("Config", "")).stem
                if re.fullmatch("[a-f0-9]{64}", config):
                    identities.add("sha256:" + config)
            elif name == "repositories":
                require(not data, "unexpected image repositories")
            else:
                require(len(data["manifests"]) == 1, "expected one OCI image")
                for item in data["manifests"]:
                    identities.add(item.get("digest"))
                    annotations = item.get("annotations", {})
                    require(not annotations.get("org.opencontainers.image.ref.name") and
                            not annotations.get("io.containerd.image.name"), "unexpected OCI image name")
        require("manifest.json" in seen, "missing saved image manifest")
        require(expected_id in identities, "archive image ID mismatch")


def pack(image, proxy_image, revision, output, *, db_image=None, link_image=None, documents=False):
    require(re.fullmatch(r"[0-9a-f]{40}", revision), "expected a full Git revision")
    require(not os.path.lexists(output), "output exists")
    references = {"galpi": image, "galpi-proxy": proxy_image}
    profiles = ["documents"] if documents else []
    for profile, reference in (("db", db_image), ("link", link_image)):
        if reference is not None:
            profiles.append(profile)
            references["galpi-" + profile] = reference
    files, images = layout(profiles)
    members = set(files) | {name + ".tar" for name in images}
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp)
        for name, source in files.items():
            path = ROOT / source
            require(path.is_file() and path.resolve() == path.absolute() and path.stat().st_size <= 2**20,
                    "invalid deployment file: " + name)
            shutil.copyfile(path, stage / name)
        ids = {}
        for name, reference in references.items():
            image_id = inspect(reference, revision if name == "galpi" else None)
            ids[name] = image_id
            path = stage / (name + ".tar")
            docker("save", "--output", str(path), image_id)
            check_untagged(path, image_id)
        manifest = dict(format=FORMAT, revision=revision, images=ids,
                        sha256={n: checksum(stage / n) for n in sorted(members)})
        if profiles:
            manifest["profiles"] = sorted(profiles)
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        bundle = stage / "bundle.tar"
        with tarfile.open(bundle, "w") as tar:
            for name in sorted(members | {"manifest.json"}):
                tar.add(stage / name, arcname=name, recursive=False)
        # Publish the complete bundle without replacing any existing file.
        os.link(bundle, output)
        print("SHA256=" + checksum(bundle))


def unpack(bundle, sha256, stage):
    require(re.fullmatch("[0-9a-f]{64}", sha256), "expected an externally approved SHA-256")
    with bundle.open("rb") as stream:
        require(digest(stream) == sha256, "bundle checksum mismatch")
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode="r:") as tar:
            for entry in tar:
                require(entry.name in MEMBERS and entry.isreg() and not entry.issparse(), "invalid bundle member")
                require(entry.name in ARCHIVES or entry.size <= 2**20, "oversize deployment file")
                with (stage / entry.name).open("xb") as dest:
                    shutil.copyfileobj(tar.extractfile(entry), dest, 1024 * 1024)
    require((stage / "manifest.json").is_file(), "missing bundle manifest")
    manifest = json.loads((stage / "manifest.json").read_bytes(), object_pairs_hook=unique_fields)
    require(isinstance(manifest, dict), "invalid bundle manifest")
    profiles = manifest.get("profiles", [])
    require(isinstance(profiles, list) and all(isinstance(p, str) and p in PROFILE_FILES for p in profiles)
            and profiles == sorted(set(profiles)), "invalid bundle profiles")
    fields = {"format", "revision", "images", "sha256"}
    if profiles:
        fields.add("profiles")
    require(set(manifest) == fields and manifest["format"] == FORMAT
            and isinstance(manifest["revision"], str) and re.fullmatch("[0-9a-f]{40}", manifest["revision"]),
            "invalid bundle manifest")
    files, images = layout(profiles)
    members = set(files) | {name + ".tar" for name in images}
    require({p.name for p in stage.iterdir()} == members | {"manifest.json"}, "unexpected or missing bundle member")
    require(isinstance(manifest["images"], dict) and set(manifest["images"]) == set(images) and all(
        isinstance(value, str) and re.fullmatch("sha256:[0-9a-f]{64}", value) for value in manifest["images"].values()
    ), "invalid bundle image IDs")
    require(manifest["sha256"] == {n: checksum(stage / n) for n in members},
            "bundle member checksum mismatch")
    for name, image_id in manifest["images"].items():
        check_untagged(stage / (name + ".tar"), image_id)
    return manifest


def verify(bundle, sha256, dest=None):
    if dest is not None:
        require(not os.path.lexists(dest), "destination exists")
    with tempfile.TemporaryDirectory(dir=dest.parent if dest else None) as tmp:
        stage = Path(tmp)
        manifest = unpack(bundle, sha256, stage)
        if dest is None:
            print(json.dumps(manifest, indent=2))
            return
        tags = {}
        for name, image_id in manifest["images"].items():
            tag = name + "-offline:" + image_id.removeprefix("sha256:")
            current = docker("ls", "--no-trunc", "--quiet", tag)
            require(not current or current == image_id, "offline tag already refers to another image")
            tags[name] = tag
        for name, image_id in manifest["images"].items():
            path = stage / (name + ".tar")
            docker("load", "--input", str(path))
            revision = manifest["revision"] if name == "galpi" else None
            require(inspect(image_id, revision) == image_id, "loaded image ID mismatch")
            path.unlink()
        for name, tag in tags.items():
            docker("tag", manifest["images"][name], tag)
        dest.mkdir(mode=0o700)
        # Only non-secret bind mounts must be readable by container service UIDs.
        for path in stage.iterdir():
            path.chmod(0o644 if path.name in BIND_FILES else 0o600)
            path.rename(dest / path.name)
        for name, tag in tags.items():
            print(ALL_IMAGES[name] + "=" + tag)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    create = commands.add_parser("pack")
    create.set_defaults(action=pack)
    create.add_argument("--image", required=True)
    create.add_argument("--proxy-image", required=True)
    create.add_argument("--db-image", help="include the local PostgreSQL image and its deployment files")
    create.add_argument("--link-image", help="include the local Link image and its deployment files")
    create.add_argument("--documents", action="store_true", help="include document overlays, without model weights")
    create.add_argument("--revision", required=True)
    create.add_argument("--output", type=Path, required=True)
    for action in ("verify", "load"):
        check = commands.add_parser(action)
        check.set_defaults(action=verify)
        check.add_argument("--bundle", type=Path, required=True)
        check.add_argument("--sha256", required=True)
        if action == "load":
            check.add_argument("--dest", type=Path, required=True)
    args = vars(parser.parse_args())
    try:
        os.umask(0o077)
        args.pop("action")(**args)
    except subprocess.CalledProcessError as exc:
        parser.error(f"docker image {exc.cmd[2]} failed (exit {exc.returncode})")
    except (OSError, EOFError, tarfile.TarError, ValueError, KeyError, AttributeError, TypeError) as exc:
        parser.error(str(exc) if isinstance(exc, (OSError, ValueError)) else "invalid bundle metadata")


if __name__ == "__main__":
    main()
