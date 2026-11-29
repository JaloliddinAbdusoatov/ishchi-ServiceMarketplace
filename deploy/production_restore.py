"""Restore one authenticated production checkpoint to the private, local-peer drill."""
import argparse
from pathlib import Path

from ishchi_paths import PROD_LEDGER, PROD_ROOT
from production_backup import COMPOSE, SECRETS
from restore_engine import RestoreTarget, restore

TARGET = RestoreTarget(tuple(COMPOSE + ["-f", str(Path(__file__).with_name("compose.production-restore.yml"))]),
                       "postgres-drill", "ishchi_marketplace_restore_drill", "ishchi_drill",
                       PROD_ROOT / "restore" / "media")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint")
    parser.add_argument("--age", required=True)
    parser.add_argument("--identity", required=True)
    parser.add_argument("--ledger-head", required=True, help="Latest SHA-256 obtained independently from the recovery custodian")
    parser.add_argument("--compose-file", type=Path, default=Path(__file__).with_name("compose.production-restore.yml"))
    parser.add_argument("--service", default="postgres-drill")
    parser.add_argument("--database", default="ishchi_marketplace_restore_drill")
    parser.add_argument("--role", default="ishchi_drill")
    parser.add_argument("--media-dir", type=Path, default=PROD_ROOT / "restore" / "media")
    args = parser.parse_args()
    target = RestoreTarget(
        tuple(COMPOSE + ["-f", str(args.compose_file)]),
        args.service,
        args.database,
        args.role,
        args.media_dir,
    )
    restore(target, args.checkpoint, args.age, args.identity, ledger_path=PROD_LEDGER / "erasure-ledger.json",
            ledger_key_path=SECRETS / "manifest_key", ledger_head=args.ledger_head, require_parity=True)
