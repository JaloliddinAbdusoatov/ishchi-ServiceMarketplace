"""Reusable UI card and status badge helpers."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout


def make_card(title: str = "") -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("Card")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(14, 12, 14, 12)
    lay.setSpacing(6)
    if title:
        lbl = QLabel(title)
        lbl.setObjectName("CardTitle")
        lay.addWidget(lbl)
    return frame, lay


def make_metric_card(title: str, initial: str = "-") -> tuple[QFrame, QLabel, QLabel]:
    frame, lay = make_card(title)
    val = QLabel(initial)
    val.setObjectName("MetricValue")
    val.setWordWrap(True)
    sub = QLabel("")
    sub.setWordWrap(True)
    lay.addWidget(val)
    lay.addWidget(sub)
    return frame, val, sub


def set_status_color(label: QLabel, state: str) -> None:
    s = state.upper()
    if any(k in s for k in ("ONLINE", "HEALTHY", "PASS", "VERIFIED", "CONFIGURED", "RUNNING", "VALID")):
        color = "#10B981"
    elif any(k in s for k in ("STARTING", "STOPPING", "DEGRADED", "WARNING", "OVERDUE")):
        color = "#F59E0B"
    elif any(k in s for k in ("ERROR", "FAIL", "EXPIRED", "MISSING", "UNAVAILABLE")):
        color = "#EF4444"
    else:
        color = "#94A3B8"
    label.setStyleSheet(f"color: {color}; font-weight: 700;")
