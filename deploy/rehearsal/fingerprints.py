"""Fingerprint and semantically verify synthetic source vs restored PostgreSQL and media state."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

from production_preflight import release_inputs

from checkpoint_parity import (RAW_FINGERPRINT_SQL, STRUCTURED_SNAPSHOT_SQL, canonicalize_constraint_definition,
                               compare_snapshots, compute_raw_fingerprint, media_inventory, parse_structured_snapshot)


def _run_pg_sql(which, sql):
    service, database = {
        "source": ("postgres-rehearsal-v3", "ishchi_marketplace_rehearsal_v3"),
        "restored": ("postgres-restore-v3", "ishchi_marketplace_restore_rehearsal_v3"),
    }[which]
    dc = [
        "docker", "--context", "desktop-linux", "compose", "--env-file", str(release_inputs()),
        "-p", "ishchi-rehearsal-v3", "-f", str(Path(__file__).with_name("compose.rehearsal.yml")),
    ]
    result = subprocess.run(
        dc + ["--profile", "*", "exec", "-T", "-u", "postgres", service, "psql",
              "-XAtq", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", database],
        input=sql.replace("\r\n", "\n").encode("utf-8"),
        capture_output=True,
        check=True,
    )
    return result.stdout.decode("utf-8").splitlines()


def fingerprint(which):
    return compute_raw_fingerprint(_run_pg_sql(which, RAW_FINGERPRINT_SQL))


def snapshot(which):
    raw_lines = _run_pg_sql(which, RAW_FINGERPRINT_SQL)
    struct_lines = _run_pg_sql(which, STRUCTURED_SNAPSHOT_SQL)
    return {
        "raw_sha256": compute_raw_fingerprint(raw_lines),
        "snapshot": parse_structured_snapshot(struct_lines),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=["source", "restored", "compare"])
    parser.add_argument("--source-media")
    parser.add_argument("--restored-media")
    args = parser.parse_args()
    if args.target in ("source", "restored"):
        print(fingerprint(args.target))
    else:
        src = snapshot("source")
        rst = snapshot("restored")
        src_m = media_inventory(args.source_media) if args.source_media else None
        rst_m = media_inventory(args.restored_media) if args.restored_media else None
        parity = compare_snapshots(src["snapshot"], rst["snapshot"], source_media=src_m, restored_media=rst_m)
        output = {
            "source_raw_sha256": src["raw_sha256"],
            "restored_raw_sha256": rst["raw_sha256"],
            **parity,
        }
        print(json.dumps(output, indent=2, sort_keys=True))
        if not parity["matched"]:
            sys.exit(1)
