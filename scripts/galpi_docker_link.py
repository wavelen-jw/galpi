"""Build an optional isolated Link image from a pinned local workspace, without pulling."""
import argparse
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
import tempfile

if __package__:
    from .stage_onedit import LIVE_KITS, read_workspace_archive, unpack_local_tree
else:
    from stage_onedit import LIVE_KITS, read_workspace_archive, unpack_local_tree

ROOT = Path(__file__).resolve().parents[1]


def prepare(kit, version, context):
    pins = LIVE_KITS[version]
    payload = read_workspace_archive(kit / "onedit-link-workspace.tar.gz")
    if sha256(payload).hexdigest() != pins["server"]:
        raise ValueError("Link server archive mismatch")
    workspace = context / "workspace"
    unpack_local_tree(payload, workspace)
    inventory = workspace / "runtime/runtime-files.json"
    if sha256(inventory.read_bytes()).hexdigest() != pins["inventory"]:
        raise ValueError("Link runtime inventory mismatch")
    subprocess.run(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=workspace, check=True)
    for name, target in (("link.Dockerfile", "Dockerfile"), ("link-server.mjs", "serve.mjs")):
        shutil.copyfile(ROOT / "deploy/compose" / name, context / target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--version", choices=sorted(LIVE_KITS), required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--base", required=True, help="Local Galpi image with the same Onedit kit")
    args = parser.parse_args()
    if args.base == args.image:
        parser.error("choose a separate Link tag")
    # Refuse an absent base before handing its name to the Docker builder.
    subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", "--", args.base], check=True)
    with tempfile.TemporaryDirectory(prefix="galpi-link-") as temp:
        prepare(args.kit, args.version, Path(temp))
        subprocess.run(["docker", "build", "--network=none", "--pull=false",
                        "--build-arg", "BASE=" + args.base,
                        "--build-arg", "ONEDIT_VERSION=" + args.version,
                        "--build-arg", "LINK_PIN=" + LIVE_KITS[args.version]["server"],
                        "--build-arg", "SDK_PIN=" + LIVE_KITS[args.version]["sdkManifest"],
                        "--tag", args.image, temp], check=True)


if __name__ == "__main__":
    main()
