"""Local scheduled checkpoint and read-only alert checks. Exit nonzero on failure."""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request

from production_backup import COMPOSE, INTERLOCK_FILE, REPO, ROOT, SECRETS, backup, backup_authorization, capture_ledger, verify
from production_secrets import resolve_openssl
from ishchi_paths import PROD_LEDGER, PROD_TRUST, assert_no_reparse_point
from local_backup import exclusive_lock, require_private_acl


def compose(*args):
    return subprocess.check_output([*COMPOSE, *args], timeout=90, text=True).strip()


def checkpoint(age, ssl):
    backup_authorization(ssl)
    with exclusive_lock(ROOT / "maintenance.lock"):
        if INTERLOCK_FILE.exists():
            raise RuntimeError("Interrupted maintenance requires operator review")
        running = set(compose("ps", "--services", "--status", "running").split())
        writers = [name for name in ("gateway", "backend") if name in running]
        try:
            if writers:
                compose("stop", *writers)
            backup(age, ssl)
        finally:
            if INTERLOCK_FILE.exists():
                raise RuntimeError("Interlock remains active; hold admission")
            if writers:
                compose("start", *reversed(writers))


def monitor(ssl):
    sys.path.insert(0, str(REPO / "backend"))
    from apps.common import production_authorization as auth
    now = datetime.now(timezone.utc)
    problems = []
    for purpose in ("runtime", "backup"):
        auth.TRUST, auth.TICKET, auth.OPENSSL = PROD_TRUST, SECRETS / (purpose + "-approval"), ssl
        gen, grant = auth._load_atomic_grant((PROD_TRUST / "owner.pem").read_bytes())
        if (grant["purpose"] != purpose or grant["deployment"] != auth.DEPLOYMENT
                or grant["release"] != (PROD_TRUST / "release").read_text().strip()
                or gen != auth._read_min_generation_floor(purpose)
                or datetime.fromisoformat(grant["not_before"]) > now
                or datetime.fromisoformat(grant["expires_at"]) <= now + timedelta(hours=24)):
            problems.append(purpose + " authorization")
    for name in ("postgres.crt", "redis.crt", "tls.crt", "origin-ca.pem", "redis-ca.pem", "postgres-ca.pem"):
        if subprocess.run([ssl, "x509", "-in", SECRETS / name, "-noout", "-checkend", "604800"],
                          capture_output=True, timeout=10).returncode:
            problems.append(name + " validity")
    if shutil.disk_usage(ROOT).free < 10 * 1024**3:
        problems.append("backup disk below 10 GiB")
    checkpoints = sorted(p.name for p in ROOT.iterdir() if re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{8}", p.name))
    if not checkpoints or now - datetime.strptime(checkpoints[-1][:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc) > timedelta(hours=26):
        problems.append("backup overdue")
    else:
        verify(checkpoints[-1])
    ready = ("import urllib.request as u; r=u.Request('http://127.0.0.1:8000/api/v1/health/ready/',"
             "headers={'Host':'emotionflow.uz','X-Forwarded-Proto':'https'}); "
             "print(u.build_opener(u.ProxyHandler({})).open(r,timeout=5).status)")
    if compose("exec", "-T", "backend", "python", "-c", ready) != "200":
        problems.append("application readiness")
    print(json.dumps({"alerts": problems}))
    return int(bool(problems))


def send_telegram_alert(message, *, secrets_dir=SECRETS, opener=None):
    """Send a sanitized operational alert via Telegram Bot using owner-protected secret files."""
    base = Path(secrets_dir)
    token_file = base / "telegram_bot_token"
    chat_file = base / "telegram_chat_id"
    for path in (token_file, chat_file):
        assert_no_reparse_point(path)
        require_private_acl(path)
    token = token_file.read_text(encoding="ascii").strip()
    chat_id = chat_file.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", token):
        raise ValueError("Invalid Telegram bot token format")
    if not re.fullmatch(r"-?\d+", chat_id):
        raise ValueError("Invalid Telegram chat ID format")
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    body = urllib.parse.urlencode({"chat_id": chat_id, "text": str(message)[:3500]}).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    open_fn = opener or urllib.request.urlopen
    with open_fn(req, timeout=10) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if not payload.get("ok"):
        raise RuntimeError("Telegram alert delivery failed")
    return True


def sync_erasure_ledger(ssl, *, off_device_dir=None):
    """Capture committed deletion audits into the HMAC erasure ledger and optionally mirror off-device."""
    backup_authorization(ssl)
    seq, digest = capture_ledger()
    mirrored_to = None
    if off_device_dir is not None:
        dest_dir = Path(off_device_dir)
        assert_no_reparse_point(dest_dir)
        if not dest_dir.is_dir():
            raise ValueError(f"Off-device ledger destination does not exist: {dest_dir}")
        src = PROD_LEDGER / "erasure-ledger.json"
        stage = dest_dir / f"erasure-ledger.json.tmp.{seq}"
        shutil.copyfile(src, stage)
        target = dest_dir / "erasure-ledger.json"
        stage.replace(target)
        mirrored_to = str(target)
    return {"seq": seq, "sha256": digest, "mirrored_to": mirrored_to}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openssl")
    sub = parser.add_subparsers(dest="action", required=True)
    job = sub.add_parser("checkpoint")
    job.add_argument("--age", required=True)
    mon = sub.add_parser("monitor")
    mon.add_argument("--telegram", action="store_true", help="Send Telegram alert when problems are detected")
    tg = sub.add_parser("test-telegram")
    tg.add_argument("--message", default="ISHCHI production monitoring test alert")
    sync = sub.add_parser("sync-ledger")
    sync.add_argument("--off-device-dir", type=Path, help="Optional owner-approved external SSD/USB directory")
    args = parser.parse_args()
    ssl = resolve_openssl(args.openssl)
    if args.action == "checkpoint":
        checkpoint(args.age, ssl)
    elif args.action == "test-telegram":
        send_telegram_alert(args.message)
        print("PASS Telegram alert delivered")
    elif args.action == "sync-ledger":
        print(json.dumps(sync_erasure_ledger(ssl, off_device_dir=args.off_device_dir)))
    else:
        code = monitor(ssl)
        if code and args.telegram:
            send_telegram_alert("ISHCHI production monitor detected alerts. Check production_maintenance.py monitor output.")
        raise SystemExit(code)
