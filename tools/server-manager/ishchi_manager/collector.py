"""Read-only live metrics and production state collector."""
from dataclasses import dataclass
from datetime import datetime, timezone
import http.client
import json
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
from typing import Any

import psutil

from .config import APPROVED_SERVICES, ManagerConfig


@dataclass
class Snapshot:
    intended_state: str
    actual_state: str
    last_error: str
    docker_running: bool
    https_ready: bool
    host_cpu_pct: float
    host_ram_pct: float
    host_ram_used_gb: float
    host_ram_total_gb: float
    disk_free_gb: float
    disk_total_gb: float
    containers: list[dict[str, Any]]
    checkpoints: list[dict[str, Any]]
    latest_checkpoint: str
    backup_age_hours: float | None
    usb_available: bool
    usb_reason: str
    usb_serial: str
    usb_fs: str
    usb_free_gb: float
    owner_keys_available: bool
    ledger_seq: int | None
    ledger_updated: str
    auth_tickets: dict[str, dict[str, Any]]
    tls_certs: dict[str, str]
    telegram_configured: bool
    cloudflared_status: str
    alerts: list[str]
    collected_utc: str


def _run(cmd: list[str], timeout: int = 8) -> tuple[int, str]:
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return res.returncode, res.stdout.strip()
    except Exception as exc:
        return 1, str(exc)


def _check_https(cfg: ManagerConfig) -> bool:
    try:
        ca = cfg.prod_root / "secrets" / "origin-ca.pem"
        conf = (cfg.prod_root / "secrets" / "connector.conf").read_text(encoding="ascii")
        m = re.search(r'"[^|]+\|([0-9a-f]+\.invalid)" 1;', conf)
        if not m or not ca.is_file():
            return False
        host_hdr = m.group(1)
        ctx = ssl.create_default_context(cafile=str(ca))
        conn = http.client.HTTPSConnection(cfg.origin_host, port=cfg.origin_port, context=ctx, timeout=4)
        sock = socket.create_connection((cfg.origin_host, cfg.origin_port), 4)
        conn.sock = ctx.wrap_socket(sock, server_hostname=cfg.domain)
        conn.request("GET", "/api/v1/health/ready/", headers={"Host": host_hdr, "CF-Connecting-IP": "198.51.100.1"})
        resp = conn.getresponse()
        conn.close()
        return resp.status == 200
    except Exception:
        return False


def collect_snapshot(cfg: ManagerConfig) -> Snapshot:
    now = datetime.now(timezone.utc)
    # 1. Host metrics
    cpu_pct = psutil.cpu_percent(interval=0.1)
    vm = psutil.virtual_memory()
    du = shutil.disk_usage(cfg.prod_root)

    # 2. Persistent state
    state_file = cfg.prod_root / "state" / "server-state.json"
    intended = "OFFLINE"
    last_err = ""
    if state_file.is_file():
        try:
            st_doc = json.loads(state_file.read_text(encoding="utf-8-sig"))
            intended = str(st_doc.get("intended_state", "OFFLINE"))
            last_err = str(st_doc.get("last_error") or "")
        except Exception:
            intended = "ERROR"

    # 3. Docker & containers
    rc_info, _ = _run(["docker", "--context", cfg.docker_context, "info", "--format", "{{.ServerVersion}}"], timeout=5)
    docker_running = (rc_info == 0)
    containers: list[dict[str, Any]] = []
    stats_map: dict[str, tuple[str, str]] = {}
    if docker_running:
        names = [f"{cfg.compose_project}-{s}-1" for s in APPROVED_SERVICES]
        rc_st, out_st = _run(["docker", "--context", cfg.docker_context, "stats", "--no-stream", "--format", "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}", *names], timeout=8)
        if rc_st == 0:
            for line in out_st.splitlines():
                parts = line.split("|", 2)
                if len(parts) == 3:
                    stats_map[parts[0]] = (parts[1], parts[2])
        for svc in APPROVED_SERVICES:
            cname = f"{cfg.compose_project}-{svc}-1"
            fmt = "{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}|{{.State.StartedAt}}|{{.RestartCount}}|{{.Config.Image}}"
            rc_i, out_i = _run(["docker", "--context", cfg.docker_context, "inspect", "--format", fmt, cname], timeout=5)
            if rc_i == 0 and "|" in out_i:
                status, health, started_at, restarts, image = out_i.split("|", 4)
            else:
                status, health, started_at, restarts, image = "missing", "none", "", "0", "-"
            cpu_s, mem_s = stats_map.get(cname, ("0.00%", "-"))
            containers.append({
                "service": svc,
                "name": cname,
                "status": status,
                "health": health,
                "started_at": started_at[:19].replace("T", " "),
                "restarts": restarts,
                "image": image,
                "cpu": cpu_s,
                "mem": mem_s,
            })
    else:
        for svc in APPROVED_SERVICES:
            containers.append({"service": svc, "name": f"{cfg.compose_project}-{svc}-1", "status": "stopped", "health": "none", "started_at": "-", "restarts": "0", "image": "-", "cpu": "-", "mem": "-"})

    running_cnt = sum(1 for c in containers if c["status"] == "running")
    healthy_cnt = sum(1 for c in containers if c["status"] == "running" and c["health"] in ("healthy", "none"))
    if not docker_running or running_cnt == 0:
        actual = "OFFLINE"
    elif healthy_cnt == len(APPROVED_SERVICES):
        actual = "ONLINE"
    else:
        actual = "DEGRADED"

    https_ready = _check_https(cfg) if (docker_running and running_cnt == len(APPROVED_SERVICES)) else False

    # 4. Backups & Ledger
    backups_dir = cfg.prod_root / "backups"
    checkpoints: list[dict[str, Any]] = []
    if backups_dir.is_dir():
        for d in sorted(backups_dir.iterdir()):
            if d.is_dir() and re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{8}", d.name):
                total_b = sum(f.stat().st_size for f in d.iterdir() if f.is_file())
                manifest_ok = (d / "manifest.json").is_file() and not any(d.glob("*.partial"))
                checkpoints.append({"name": d.name, "size_mb": round(total_b / (1024 * 1024), 3), "manifest_ok": manifest_ok})
    latest_ckpt = checkpoints[-1]["name"] if checkpoints else "NONE"
    backup_age_h: float | None = None
    if checkpoints:
        dt = datetime.strptime(latest_ckpt[:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        backup_age_h = round((now - dt).total_seconds() / 3600.0, 2)

    ledger_seq = None
    ledger_updated = "-"
    ledger_path = cfg.prod_root / "ledger" / "erasure-ledger.json"
    if ledger_path.is_file():
        try:
            pl = json.loads(ledger_path.read_text(encoding="utf-8"))["payload"]
            ledger_seq = int(pl["last_seq"])
            ledger_updated = str(pl["updated_at"])[:19].replace("T", " ")
        except Exception:
            pass

    # 5. USB check via PowerShell Get-Partition (lightweight)
    usb_avail, usb_reason, usb_fs, usb_free_gb = False, "Not checked", "-", 0.0
    ps_usb = (
        f"$v=Get-Volume -DriveLetter '{cfg.usb_drive_letter}' -ErrorAction SilentlyContinue;"
        f"$d=Get-Partition -DriveLetter '{cfg.usb_drive_letter}' -ErrorAction SilentlyContinue|Get-Disk -ErrorAction SilentlyContinue;"
        "if($v -and $d){Write-Output \"$($d.SerialNumber)|$($v.FileSystem)|$($v.SizeRemaining)\"}"
    )
    rc_u, out_u = _run(["powershell.exe", "-NoProfile", "-Command", ps_usb], timeout=6)
    if rc_u == 0 and "|" in out_u:
        ser, fs, rem = out_u.split("|", 2)
        if ser.strip() == cfg.usb_serial:
            usb_avail = True
            usb_fs = fs.strip()
            usb_free_gb = round(int(rem.strip()) / (1024 ** 3), 2)
            usb_reason = "Verified"
        else:
            usb_reason = f"Serial mismatch ({ser.strip()})"
    else:
        usb_reason = f"Drive {cfg.usb_drive_letter}: not mounted"
    owner_keys_ok = (cfg.usb_owner_keys_dir / "prod-owner.key").is_file() and (cfg.usb_owner_keys_dir / "prod-age.identity.age").is_file()

    # 6. Auth & TLS certs
    auth_tickets: dict[str, dict[str, Any]] = {}
    for p in ("runtime", "backup", "migration"):
        tf = cfg.prod_root / "secrets" / f"{p}-approval" / "ticket.json"
        if tf.is_file():
            try:
                env = json.loads(tf.read_text(encoding="utf-8"))
                pl = json.loads(env["payload"])
                exp = datetime.fromisoformat(pl["expires_at"])
                auth_tickets[p] = {"gen": env["generation"], "expires": pl["expires_at"][:19].replace("T", " "), "valid": exp > now}
            except Exception:
                auth_tickets[p] = {"gen": "?", "expires": "INVALID", "valid": False}
        else:
            auth_tickets[p] = {"gen": "-", "expires": "MISSING", "valid": False}

    tls_certs: dict[str, str] = {}
    for c in ("tls.crt", "postgres.crt", "redis.crt"):
        rc_c, out_c = _run([str(cfg.openssl_exe), "x509", "-in", str(cfg.prod_root / "secrets" / c), "-enddate", "-noout"], timeout=4)
        tls_certs[c] = out_c.replace("notAfter=", "") if rc_c == 0 else "ERROR"

    # 7. Telegram & Cloudflared
    tg_ok = (cfg.prod_root / "secrets" / "telegram_bot_token").is_file() and (cfg.prod_root / "secrets" / "telegram_chat_id").is_file()
    rc_cf, out_cf = _run(["powershell.exe", "-NoProfile", "-Command", "(Get-Service *cloudflared* -ErrorAction SilentlyContinue).Status"], timeout=4)
    cf_status = out_cf if (rc_cf == 0 and out_cf) else "Unknown"

    alerts: list[str] = []
    if intended == "ONLINE" and actual != "ONLINE":
        alerts.append(f"Production state mismatch: intended={intended}, actual={actual}")
    if intended == "ONLINE" and not https_ready:
        alerts.append("Private HTTPS readiness failed on 127.0.0.1:8443")
    if not auth_tickets["runtime"]["valid"] or not auth_tickets["backup"]["valid"]:
        alerts.append("Runtime or backup authorization ticket expired/invalid")
    if not usb_avail:
        alerts.append(f"USB backup drive unavailable ({usb_reason})")
    if backup_age_h is not None and backup_age_h > cfg.backup_max_age_hours:
        alerts.append(f"Latest backup is {backup_age_h}h old (> {cfg.backup_max_age_hours}h)")

    return Snapshot(
        intended_state=intended,
        actual_state=actual,
        last_error=last_err,
        docker_running=docker_running,
        https_ready=https_ready,
        host_cpu_pct=round(cpu_pct, 1),
        host_ram_pct=round(vm.percent, 1),
        host_ram_used_gb=round(vm.used / (1024 ** 3), 2),
        host_ram_total_gb=round(vm.total / (1024 ** 3), 2),
        disk_free_gb=round(du.free / (1024 ** 3), 2),
        disk_total_gb=round(du.total / (1024 ** 3), 2),
        containers=containers,
        checkpoints=checkpoints,
        latest_checkpoint=latest_ckpt,
        backup_age_hours=backup_age_h,
        usb_available=usb_avail,
        usb_reason=usb_reason,
        usb_serial=cfg.usb_serial if usb_avail else "-",
        usb_fs=usb_fs,
        usb_free_gb=usb_free_gb,
        owner_keys_available=owner_keys_ok,
        ledger_seq=ledger_seq,
        ledger_updated=ledger_updated,
        auth_tickets=auth_tickets,
        tls_certs=tls_certs,
        telegram_configured=tg_ok,
        cloudflared_status=cf_status,
        alerts=alerts,
        collected_utc=now.strftime("%Y-%m-%d %H:%M:%S UTC"),
    )
