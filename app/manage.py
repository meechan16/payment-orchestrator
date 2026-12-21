"""Operator commands that need no running API.

    python -m app.manage create-merchant "Acme" [--webhook-url https://acme.example/hooks]
    python -m app.manage create-key mer_...
    python -m app.manage revoke-key key_...
"""
import argparse
import json

from . import config, db, merchants


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m app.manage")
    sub = parser.add_subparsers(dest="command", required=True)
    cm = sub.add_parser("create-merchant", help="create a merchant and print its first API key")
    cm.add_argument("name")
    cm.add_argument("--webhook-url")
    ck = sub.add_parser("create-key", help="add an API key to a merchant (for rotation)")
    ck.add_argument("merchant_id")
    rk = sub.add_parser("revoke-key", help="revoke an API key")
    rk.add_argument("key_id")
    args = parser.parse_args(argv)

    config.validate()
    db.pool.open(wait=True, timeout=30)
    db.check_schema()
    try:
        if args.command == "create-merchant":
            m, api_key, secret = merchants.create(args.name, args.webhook_url)
            out = {"merchant_id": m["id"], "api_key": api_key, "webhook_secret": secret}
        elif args.command == "create-key":
            with db.tx() as c:
                row, api_key = merchants.add_key(c, args.merchant_id)
            out = {"key_id": row["id"], "api_key": api_key}
        else:
            row = merchants.revoke_key(args.key_id)
            if not row:
                parser.error(f"no such key: {args.key_id}")
            out = {"key_id": row["id"], "revoked_at": row["revoked_at"].isoformat()}
    finally:
        db.pool.close()
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
