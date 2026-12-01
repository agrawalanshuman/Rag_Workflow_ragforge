import argparse
import sys
from uuid import UUID

from ragforge.core.auth import issue_key
from ragforge.db.session import SessionLocal
from ragforge.ingestion.reindex import reindex


def main() -> None:
    parser = argparse.ArgumentParser(prog="ragforge")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create-key", help="Issue a tenant API key")
    create.add_argument(
        "--tenant", type=UUID, help="Existing tenant UUID (default: create a tenant)"
    )
    refresh = commands.add_parser("reindex", help="Re-embed chunks for the configured model")
    refresh.add_argument("--tenant", type=UUID, help="Limit to a single tenant")
    args = parser.parse_args()
    if args.command == "reindex":
        print(f"Re-embedded {reindex(args.tenant)} chunks")
        return
    with SessionLocal() as db:
        try:
            tenant_id, token = issue_key(db, args.tenant)
        except ValueError as exc:
            parser.error(str(exc))
    print(f"Tenant {tenant_id}", file=sys.stderr)
    print(token)


if __name__ == "__main__":
    main()
