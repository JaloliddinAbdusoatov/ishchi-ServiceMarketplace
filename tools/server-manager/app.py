"""Entry point for ISHCHI Server Manager desktop application."""
import sys
from PySide6.QtWidgets import QApplication

from ishchi_manager.config import load_config
from ishchi_manager.ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("ISHCHI Server Manager")
    app.setQuitOnLastWindowClosed(False)
    cfg = load_config()
    win = MainWindow(cfg)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
