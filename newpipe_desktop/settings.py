from __future__ import annotations

import os

from PySide6.QtCore import QSettings, QStandardPaths

from . import APP_ID


def data_dir() -> str:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    p = os.path.join(base, APP_ID)
    os.makedirs(p, exist_ok=True)
    return p


def cache_dir() -> str:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    p = os.path.join(base, APP_ID)
    os.makedirs(p, exist_ok=True)
    return p


def default_download_dir() -> str:
    d = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
    return os.path.join(d or os.path.expanduser("~/Downloads"), "NewPipe")


class Settings:
    DEFAULTS = {
        "start_page": "trending",
        "theme": "system",
        "default_height": 720,
        "engine": "auto",           # auto | mpv | qt
        "autoplay_next": True,
        "resume_position": True,
        "save_history": True,
        "save_searches": True,
        "download_dir": "",
        "audio_format": "m4a",
        "proxy": "",
    }

    def __init__(self, org: str = APP_ID):
        self.q = QSettings(org, APP_ID)

    def get(self, key):
        default = self.DEFAULTS[key]
        v = self.q.value(key, default, type=type(default))
        if key == "download_dir" and not v:
            return default_download_dir()
        return v

    def set(self, key, value):
        self.q.setValue(key, value)
