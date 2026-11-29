"""Approved isolated rehearsal restore target."""
import argparse
from pathlib import Path
from ishchi_paths import REHEARSAL_V3_RESTORE
from local_backup import restrict_new_directory
from production_backup import COMPOSE
import restore_engine as engine

MEDIA = REHEARSAL_V3_RESTORE
RESTORE = "ishchi_marketplace_restore_rehearsal_v3"
TARGET = engine.RestoreTarget(tuple(COMPOSE), "postgres-restore-v3", RESTORE, "ishchi_rh3_restore", MEDIA)
authenticated_ledger = engine.authenticated_ledger


def restore(checkpoint, age, identity, *, ledger_path=None, ledger_key_path=None):
    return engine.restore(TARGET, checkpoint, age, identity, ledger_path=ledger_path, ledger_key_path=ledger_key_path)


def replay_ledger(ledger):
    return engine.replay_ledger(ledger, TARGET)


def parse_restore_preflight(raw, *, expected_db=RESTORE, expected_user="postgres"):
    return engine.parse_restore_preflight(raw, expected_db=expected_db, expected_user=expected_user)


def validate_and_extract_media(media_bytes, destination=MEDIA):
    return engine.validate_and_extract_media(media_bytes, destination, protect=restrict_new_directory)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("checkpoint")
    p.add_argument("--age", required=True)
    p.add_argument("--identity", required=True)
    p.add_argument("--ledger")
    p.add_argument("--ledger-key")
    args = p.parse_args()
    restore(args.checkpoint, args.age, args.identity, ledger_path=args.ledger, ledger_key_path=args.ledger_key)
