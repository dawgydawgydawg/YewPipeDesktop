from __future__ import annotations

import os

from PySide6.QtCore import QSettings, QStandardPaths

from . import APP_ID


def data_dir() -> str:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    p = os.path.join(base, APP_ID)
    os.makedirs(p, exist_ok=True)
    return p


def migrate_legacy() -> None:
    """One-time move of data and settings saved under the app's first name (newpipe-desktop)."""
    old_id = "newpipe-desktop"
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    old, new = os.path.join(base, old_id), os.path.join(base, APP_ID)
    try:
        if os.path.isdir(old) and not os.path.exists(new):
            os.rename(old, new)
        old_db, new_db = os.path.join(new, "newpipe.db"), os.path.join(new, "yewpipe.db")
        if os.path.exists(old_db) and not os.path.exists(new_db):
            os.rename(old_db, new_db)
        conf = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
        old_conf = os.path.join(conf, old_id, old_id + ".conf")
        new_conf = os.path.join(conf, APP_ID, APP_ID + ".conf")
        if os.path.exists(old_conf) and not os.path.exists(new_conf):
            os.makedirs(os.path.dirname(new_conf), exist_ok=True)
            os.rename(old_conf, new_conf)
    except OSError:
        pass        # keep starting with empty data rather than fail on a permissions problem


def cache_dir() -> str:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    p = os.path.join(base, APP_ID)
    os.makedirs(p, exist_ok=True)
    return p


def default_download_dir() -> str:
    d = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
    return os.path.join(d or os.path.expanduser("~/Downloads"), "YewPipe")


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
