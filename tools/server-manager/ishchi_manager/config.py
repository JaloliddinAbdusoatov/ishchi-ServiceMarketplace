"""Validated configuration and dark/light QSS themes for ISHCHI Server Manager."""
from dataclasses import dataclass
import json
from pathlib import Path

APPROVED_SERVICES = ("gateway", "backend", "postgres-production", "redis-production")
APPROVED_SCRIPTS = (
    "start-server.ps1",
    "stop-server.ps1",
    "restart-server.ps1",
    "status-server.ps1",
    "backup-server.ps1",
    "logs-server.ps1",
    "renew-authorization.ps1",
    "monitor-server.ps1",
)

DEFAULT_CONFIG_PATH = Path("D:/ISHCHI/production/management/config.json")


@dataclass(frozen=True)
class ManagerConfig:
    compose_project: str
    docker_context: str
    domain: str
    origin_host: str
    origin_port: int
    prod_root: Path
    repo_root: Path
    mgmt_dir: Path
    python_exe: Path
    openssl_exe: Path
    cosign_exe: Path
    age_exe: Path
    usb_drive_letter: str
    usb_serial: str
    usb_owner_keys_dir: Path
    usb_backup_dir: Path
    backup_max_age_hours: int

    def script_path(self, name: str) -> Path:
        if name not in APPROVED_SCRIPTS:
            raise ValueError(f"Unapproved management script: {name}")
        p = (self.mgmt_dir / name).resolve()
        if not p.is_file() or p.parent != self.mgmt_dir.resolve():
            raise FileNotFoundError(f"Missing management script: {p}")
        return p


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> ManagerConfig:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    prod_root = Path(raw["prod_root"])
    return ManagerConfig(
        compose_project=str(raw["compose_project"]),
        docker_context=str(raw["docker_context"]),
        domain=str(raw["domain"]),
        origin_host=str(raw["origin_host"]),
        origin_port=int(raw["origin_port"]),
        prod_root=prod_root,
        repo_root=Path(raw["repo_root"]),
        mgmt_dir=prod_root / "management",
        python_exe=Path(raw["python_exe"]),
        openssl_exe=Path(raw["openssl_exe"]),
        cosign_exe=Path(raw["cosign_exe"]),
        age_exe=Path(raw["age_exe"]),
        usb_drive_letter=str(raw["usb_drive_letter"]),
        usb_serial=str(raw["usb_serial"]),
        usb_owner_keys_dir=Path(raw["usb_owner_keys_dir"]),
        usb_backup_dir=Path(raw["usb_backup_dir"]),
        backup_max_age_hours=int(raw.get("backup_max_age_hours", 24)),
    )


DARK_QSS = """
QMainWindow, QWidget { background-color: #0B1220; color: #E2E8F0; font-family: "Segoe UI", sans-serif; font-size: 13px; }
QFrame#Sidebar { background-color: #0F172A; border-right: 1px solid #1E293B; }
QFrame#Card { background-color: #111B2E; border: 1px solid #1E293B; border-radius: 10px; }
QLabel#PageTitle { font-size: 20px; font-weight: 700; color: #F8FAFC; }
QLabel#CardTitle { font-size: 12px; font-weight: 600; color: #94A3B8; text-transform: uppercase; }
QLabel#MetricValue { font-size: 18px; font-weight: 700; color: #F8FAFC; }
QPushButton#NavBtn { text-align: left; padding: 10px 14px; border-radius: 8px; border: none; color: #94A3B8; background: transparent; font-weight: 600; }
QPushButton#NavBtn:hover { background-color: #1E293B; color: #F8FAFC; }
QPushButton#NavBtn[active="true"] { background-color: #1D4ED8; color: #FFFFFF; }
QPushButton#PrimaryBtn { background-color: #2563EB; color: #FFFFFF; border: none; border-radius: 6px; padding: 8px 14px; font-weight: 600; }
QPushButton#PrimaryBtn:hover { background-color: #1D4ED8; }
QPushButton#PrimaryBtn:disabled { background-color: #1E293B; color: #64748B; }
QPushButton#SuccessBtn { background-color: #059669; color: #FFFFFF; border: none; border-radius: 6px; padding: 8px 14px; font-weight: 600; }
QPushButton#SuccessBtn:hover { background-color: #047857; }
QPushButton#DangerBtn { background-color: #DC2626; color: #FFFFFF; border: none; border-radius: 6px; padding: 8px 14px; font-weight: 600; }
QPushButton#DangerBtn:hover { background-color: #B91C1C; }
QPushButton#SecondaryBtn { background-color: #1E293B; color: #E2E8F0; border: 1px solid #334155; border-radius: 6px; padding: 8px 14px; font-weight: 600; }
QPushButton#SecondaryBtn:hover { background-color: #334155; }
QTableWidget { background-color: #0F172A; alternate-background-color: #111B2E; border: 1px solid #1E293B; border-radius: 6px; gridline-color: #1E293B; }
QHeaderView::section { background-color: #1E293B; color: #CBD5E1; padding: 6px; border: none; font-weight: 600; }
QPlainTextEdit, QLineEdit, QComboBox { background-color: #090E1A; color: #E2E8F0; border: 1px solid #1E293B; border-radius: 6px; padding: 6px; }
"""

LIGHT_QSS = """
QMainWindow, QWidget { background-color: #F1F5F9; color: #0F172A; font-family: "Segoe UI", sans-serif; font-size: 13px; }
QFrame#Sidebar { background-color: #FFFFFF; border-right: 1px solid #CBD5E1; }
QFrame#Card { background-color: #FFFFFF; border: 1px solid #CBD5E1; border-radius: 10px; }
QLabel#PageTitle { font-size: 20px; font-weight: 700; color: #0F172A; }
QLabel#CardTitle { font-size: 12px; font-weight: 600; color: #475569; text-transform: uppercase; }
QLabel#MetricValue { font-size: 18px; font-weight: 700; color: #0F172A; }
QPushButton#NavBtn { text-align: left; padding: 10px 14px; border-radius: 8px; border: none; color: #475569; background: transparent; font-weight: 600; }
QPushButton#NavBtn:hover { background-color: #E2E8F0; color: #0F172A; }
QPushButton#NavBtn[active="true"] { background-color: #2563EB; color: #FFFFFF; }
QPushButton#PrimaryBtn { background-color: #2563EB; color: #FFFFFF; border: none; border-radius: 6px; padding: 8px 14px; font-weight: 600; }
QPushButton#SuccessBtn { background-color: #059669; color: #FFFFFF; border: none; border-radius: 6px; padding: 8px 14px; font-weight: 600; }
QPushButton#DangerBtn { background-color: #DC2626; color: #FFFFFF; border: none; border-radius: 6px; padding: 8px 14px; font-weight: 600; }
QPushButton#SecondaryBtn { background-color: #E2E8F0; color: #0F172A; border: 1px solid #CBD5E1; border-radius: 6px; padding: 8px 14px; font-weight: 600; }
QTableWidget { background-color: #FFFFFF; alternate-background-color: #F8FAFC; border: 1px solid #CBD5E1; border-radius: 6px; gridline-color: #E2E8F0; }
QHeaderView::section { background-color: #E2E8F0; color: #334155; padding: 6px; border: none; font-weight: 600; }
QPlainTextEdit, QLineEdit, QComboBox { background-color: #FFFFFF; color: #0F172A; border: 1px solid #CBD5E1; border-radius: 6px; padding: 6px; }
"""
