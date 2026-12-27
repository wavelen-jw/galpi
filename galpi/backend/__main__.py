import argparse
import os
from pathlib import Path
from .store import DEFAULT_DATA_DIR, Store


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["user", "serve", "prune", "reindex"])
    p.add_argument("--org", default="local")
    p.add_argument("--port", type=int, default=8917)
    p.add_argument("--token-file", type=Path)
    p.add_argument("--data-dir", type=Path)
    p.add_argument("--owner")
    p.add_argument(
        "--workspace",
        help="also rebuild authorized conversation/memory records for this exact scope",
    )
    p.add_argument("--destination")
    p.add_argument("--max-batches", type=int)
    args = p.parse_args()
    if args.command == "reindex" and (
        not args.owner
        or not args.data_dir
        or not (args.data_dir / ".galpi-primary").is_file()
    ):
        p.error(
            "reindex requires --owner and --data-dir pointing to an existing PostgreSQL store"
        )
    if (
        args.command == "reindex"
        and args.workspace is not None
        and not args.destination
    ):
        p.error("record reindex also requires --destination")
    if args.max_batches is not None and args.max_batches < 1:
        p.error("--max-batches must be positive")
    root = Path(os.getenv("CHATNEXT_DATA", DEFAULT_DATA_DIR))
    store = Store(args.data_dir or root)
    if args.command == "user":
        path = args.token_file or root / "login-token"
        with path.open("x") as f:
            f.write(store.identity(args.org) + "\n")
        print(f"Local login token saved to {path}")
    elif args.command == "reindex":
        from .reindex import rebuild
        import json

        print(
            json.dumps(
                rebuild(
                    store,
                    args.owner,
                    args.workspace,
                    args.destination,
                    args.max_batches,
                )
            )
        )
    elif args.command == "prune":
        store.prune(int(os.getenv("CHATNEXT_RETENTION_DAYS", "90")))
    else:
        import uvicorn

        uvicorn.run(
            "galpi.backend.api:create_app",
            factory=True,
            host="127.0.0.1",
            port=args.port,
            access_log=False,
        )


if __name__ == "__main__":
    main()
