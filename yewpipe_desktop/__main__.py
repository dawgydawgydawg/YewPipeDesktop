from __future__ import annotations

import argparse
import os
import sys

from PySide6.QtGui import QSurfaceFormat
from PySide6.QtWidgets import QApplication

from . import APP_ID, DESKTOP_ID, __version__, extractor, tasks
from .app import MainWindow, app_icon, apply_theme
from .db import DB
from .settings import Settings, data_dir, migrate_legacy


def main(argv=None):
    ap = argparse.ArgumentParser(prog=APP_ID, description="Privacy-friendly YouTube client for the Linux desktop, inspired by NewPipe")
    ap.add_argument("url", nargs="?", help="video / channel / playlist link to open")
    ap.add_argument("--mock", action="store_true", help="offline demo mode with fake data")
    ap.add_argument("--version", action="version", version=__version__)
    args, qt_args = ap.parse_known_args(argv)

    fmt = QSurfaceFormat()          # libmpv's renderer wants a modern GL context
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication([sys.argv[0]] + qt_args)
    app.setApplicationName("YewPipe Desktop")
    app.setDesktopFileName(DESKTOP_ID)
    app.setProperty("_system_style", app.style().objectName())
    app.setWindowIcon(app_icon())
    tasks.init()

    if args.mock or os.environ.get("YEWPIPE_MOCK"):
        extractor.use_mock()
    if not args.mock:
        migrate_legacy()
    settings = Settings("yewpipe-desktop-mock" if args.mock else APP_ID)
    extractor.backend.proxy = settings.get("proxy")
    db = DB(":memory:" if args.mock else os.path.join(data_dir(), "yewpipe.db"))
    apply_theme(app, settings.get("theme"))

    win = MainWindow(settings, db, app)
    win.show()
    if args.url:
        win.search.setText(args.url)
        win.do_search()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
