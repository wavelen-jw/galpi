"""Offline recovery of detached, local Galpi Docker volumes, using the same PG16 image."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import subprocess
import sys
import tarfile

FORMAT = "galpi-cold-pg16-v1"
LABEL = "org.galpi.restore"
NAMES = {"db": "GALPI_DB_VOLUME", "data": "GALPI_VOLUME", "link": "GALPI_LINK_VOLUME"}
REQUIRED = {
    "db": {"PG_VERSION", "global/pg_control", "postgresql.conf"},
    "data": {"galpi/access.json", "galpi/work/.galpi", "galpi/work/.galpi-primary",
             "galpi/preview/.galpi-primary", "galpi/work/files/.galpi-volume",
             "galpi/preview/files/.galpi-volume"},
    "link": {"workspace/private.json"},
}
# A data/checkpoint pair copied mid-write is not a valid cold snapshot.
STOPPED = """
export LC_ALL=C
test "$(cat /volume/PG_VERSION)" = 16
test ! -e /volume/postmaster.pid
pg_controldata /volume | grep -Eq '^Database cluster state: +shut down$'
# Older installations may have disabled checksums. Check every enabled cluster.
version=$(pg_controldata /volume | awk '/^Data page checksum version:/ {print $NF}')
case "$version" in
  0) echo "WARNING: PostgreSQL page checksums disabled" >&2 ;;
  1) pg_checksums --check -D /volume ;;
  *) exit 1 ;;
esac
"""


def require(condition, message):
    if not condition:
        raise ValueError(message)


def docker(*args, stdin=None, stdout=subprocess.PIPE):
    # Neither tar member paths nor database diagnostics belong in operator logs.
    proc = subprocess.run(["docker", *args], stdin=stdin, stdout=stdout,
                          stderr=subprocess.PIPE, timeout=7200)
    require(proc.returncode == 0, f"Docker {args[0]} failed. Check detached volumes and PG16 state.")
    if STOPPED in args and b"WARNING: PostgreSQL page checksums disabled" in proc.stderr.splitlines():
        print("WARNING: PostgreSQL page checksums disabled", file=sys.stderr)
    return (proc.stdout or b"").decode().strip()


def engine(image):
    require(not os.getenv("DOCKER_HOST") and docker("context", "show") == "default",
            "local default Docker engine required")
    identity = docker("image", "inspect", "--format", "{{.Id}}", "--", image)
    require(re.fullmatch("sha256:[0-9a-f]{64}", identity), "invalid image ID")
    return identity


def volume_names(db, data, link):
    volumes = {"db": db, "data": data}
    if link is not None:
        volumes["link"] = link
    require(len(set(volumes.values())) == len(volumes) and all(
        re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{1,127}", name) for name in volumes.values()
    ), "distinct local volume names required")
    return volumes


def detached(volume, nonce=None):
    info, = json.loads(docker("volume", "inspect", volume))
    require(info["Name"] == volume and info["Driver"] == "local" and not info.get("Options"),
            "only plain local named volumes are supported")
    if nonce:
        require((info.get("Labels") or {}).get(LABEL) == nonce, "target volume already exists")
    require(not docker("ps", "-aq", "--filter", "volume=" + volume), "detach all containers first")


def helper(image, volume, program, *args, src=None, dest=None, write=False):
    # GNU tar in the pinned PG image preserves numeric owners (including 10001).
    # The archive never extracts into a host directory. No host socket or network.
    mount = f"type=volume,source={volume},target=/volume,volume-nocopy"
    flags = ["--cap-add=DAC_OVERRIDE"]
    if write:
        flags.extend(("--cap-add=CHOWN", "--cap-add=FOWNER"))
    else:
        mount += ",readonly"
    docker("run", "--rm", "--pull=never", "--network=none", "--read-only", "--log-driver=none",
           "--security-opt=no-new-privileges", "--user=0:0", "--cap-drop=ALL", *flags, "-i",
           "--mount", mount, "--entrypoint", program, image, *args, stdin=src,
           stdout=dest if dest is not None else subprocess.DEVNULL)


def inspect_archive(stream, kind, expected=None):
    stream.seek(0)
    digest = sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    actual = digest.hexdigest()
    require(expected is None or expected == actual, "volume checksum mismatch")
    stream.seek(0)
    files = set()
    seen = set()
    with tarfile.open(fileobj=stream, mode="r:") as archive:
        for entry in archive:
            path = PurePosixPath(entry.name)
            require(not path.is_absolute() and ".." not in path.parts and path not in seen
                    and (entry.isdir() or entry.isreg()) and not entry.issparse()
                    and not entry.mode & 0o6000, "invalid or unsupported volume entry")
            seen.add(path)
            if kind == "data" and len(path.parts) == 4 and path.parts[:3] in (
                    ("galpi", "work", "files"), ("galpi", "preview", "files")):
                if path.name == ".galpi-volume":
                    require(entry.isreg() and entry.size == 32 and
                            re.fullmatch(rb"[0-9a-f]{32}", archive.extractfile(entry).read(33)),
                            "invalid volume marker")
                elif re.fullmatch("[0-9a-f]{64}", path.name):
                    require(entry.isreg(), "invalid attachment type")
                    with archive.extractfile(entry) as src:
                        content = sha256()
                        for block in iter(lambda: src.read(1024**2), b""):
                            content.update(block)
                    require(content.hexdigest() == path.name, "damaged attachment")
            if entry.isreg() and entry.size:
                files.add(str(path))
    require(REQUIRED[kind] <= files, "volume incomplete or wrong role")
    stream.seek(0)
    return actual


def snapshot(image, volumes, out):
    image = engine(image)
    for name in volumes.values():
        detached(name)
    helper(image, volumes["db"], "/bin/sh", "-ec", STOPPED)
    out.mkdir(mode=0o700)
    hashes = {}
    for kind, volume in volumes.items():
        with (out / (kind + ".tar")).open("x+b") as stream:
            helper(image, volume, "tar", "--numeric-owner", "--hard-dereference",
                   "--one-file-system", "-C", "/volume", "-cf", "-", ".", dest=stream)
            os.fsync(stream.fileno())
            hashes[kind] = inspect_archive(stream, kind)
    for name in volumes.values():
        detached(name)
    manifest = json.dumps(dict(format=FORMAT, image=image, sha256=hashes), sort_keys=True).encode()
    with (out / "manifest.json").open("xb") as stream:
        stream.write(manifest)
        stream.flush()
        os.fsync(stream.fileno())
    return sha256(manifest).hexdigest()


def verified(stack, source, checksum):
    manifest = source / "manifest.json"
    require(not manifest.is_symlink() and manifest.is_file() and manifest.stat().st_size <= 4096,
            "missing or invalid manifest")
    raw = manifest.read_bytes()
    require(sha256(raw).hexdigest() == checksum, "use the externally recorded manifest digest")
    meta = json.loads(raw)
    require(meta["format"] == FORMAT and set(meta["sha256"]) in ({"db", "data"}, set(NAMES)),
            "unknown snapshot format or volume set")
    files = {}
    for key, digest in meta["sha256"].items():
        path = source / (key + ".tar")
        require(not path.is_symlink() and path.is_file(), "missing archive")
        stream = stack.enter_context(path.open("rb", buffering=0))
        require(re.fullmatch("[0-9a-f]{64}", digest), "invalid archive digest")
        inspect_archive(stream, key, digest)
        files[key] = stream
    return meta["image"], files


def restore(image, volumes, source, checksum):
    # Authenticate all members before creating anything. Leave partial destinations
    # quarantined on failure; never remove a volume based on an operator-supplied name.
    with ExitStack() as stack:
        expected, streams = verified(stack, source, checksum)
        require(set(volumes) == set(streams), "supply exactly the backed-up volume set")
        image = engine(image)
        require(image == expected, "use the original database image")
        existing = set(docker("volume", "ls", "--quiet").splitlines())
        require(existing.isdisjoint(volumes.values()), "restore only to unused names")
        nonce = secrets.token_hex(16)
        for volume in volumes.values():
            docker("volume", "create", "--label", LABEL + "=" + nonce, volume)
            detached(volume, nonce)
        for key, stream in streams.items():
            volume = volumes[key]
            # --keep-old-files would also skip the mount root's owner and mode.
            # Reject a populated target inside the same mount before extraction.
            helper(image, volume, "/bin/sh", "-ec",
                   'entries=$(ls -A /volume); test -z "$entries"; '
                   'exec tar -C /volume --numeric-owner --same-owner --same-permissions -xf -',
                   src=stream, write=True)
            stream.seek(0)
            helper(image, volume, "tar", "-C", "/volume", "--numeric-owner", "-df", "-", src=stream)
        helper(image, volumes["db"], "/bin/sh", "-ec", STOPPED)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("snapshot", "restore", "verify"):
        op = sub.add_parser(action)
        if action != "verify":
            op.add_argument("--image", required=True)
            op.add_argument("--db-volume", required=True)
            op.add_argument("--data-volume", required=True)
            op.add_argument("--link-volume")
        if action == "snapshot":
            op.add_argument("--out", required=True, type=Path)
        else:
            op.add_argument("--source", required=True, type=Path)
            op.add_argument("--sha256", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.action == "verify":
            with ExitStack() as stack:
                verified(stack, args.source, args.sha256)
            print("Verified archive hashes and member types")
            return
        names = volume_names(args.db_volume, args.data_volume, args.link_volume)
        if args.action == "snapshot":
            print("SHA256=" + snapshot(args.image, names, args.out))
        else:
            restore(args.image, names, args.source, args.sha256)
            for role, name in names.items():
                print(NAMES[role] + "=" + name)
    except ValueError as exc:
        parser.error(str(exc))
    except (OSError, EOFError, KeyError, TypeError, tarfile.TarError, subprocess.TimeoutExpired):
        parser.error("incomplete snapshot or Docker operation; isolate any partial destination")


if __name__ == "__main__":
    main()
