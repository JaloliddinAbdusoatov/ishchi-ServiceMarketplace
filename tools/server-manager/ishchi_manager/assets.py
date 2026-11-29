"""Programmatic ISHCHI Server Manager icon generator using Qt QPainter."""
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap


def render_badge_pixmap(size: int = 256, state: str = "ONLINE") -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Navy rounded square background
    p.setBrush(QColor("#0F172A"))
    p.setPen(QPen(QColor("#2563EB"), max(2, size // 32)))
    pad = max(2, size // 16)
    p.drawRoundedRect(pad, pad, size - 2 * pad, size - 2 * pad, size // 5, size // 5)

    # State accent dot
    dot_color = {
        "ONLINE": "#10B981",
        "STARTING": "#F59E0B",
        "STOPPING": "#F59E0B",
        "ERROR": "#EF4444",
        "OFFLINE": "#64748B",
    }.get(state.upper(), "#3B82F6")

    # Server rack bars
    bar_w = int(size * 0.56)
    bar_h = max(4, int(size * 0.11))
    x0 = (size - bar_w) // 2
    for idx, y_frac in enumerate((0.28, 0.45, 0.62)):
        y0 = int(size * y_frac)
        p.setBrush(QColor("#1E293B"))
        p.setPen(QPen(QColor("#3B82F6"), max(1, size // 64)))
        p.drawRoundedRect(x0, y0, bar_w, bar_h, bar_h // 3, bar_h // 3)
        p.setBrush(QColor(dot_color if idx == 0 else "#38BDF8"))
        p.setPen(Qt.PenStyle.NoPen)
        r = max(2, bar_h // 3)
        p.drawEllipse(x0 + bar_w - r * 3, y0 + (bar_h - r * 2) // 2, r * 2, r * 2)

    p.end()
    return pm


def ensure_app_icons(asset_dir: Path) -> tuple[Path, Path]:
    asset_dir.mkdir(parents=True, exist_ok=True)
    png_path = asset_dir / "ishchi-server-manager.png"
    ico_path = asset_dir / "ishchi-server-manager.ico"
    pm = render_badge_pixmap(256, "ONLINE")
    pm.save(str(png_path), "PNG")
    # Save ICO using QPixmap/QImage
    pm.save(str(ico_path), "ICO")
    return png_path, ico_path


def tray_icon_for_state(state: str) -> QIcon:
    return QIcon(render_badge_pixmap(64, state))
