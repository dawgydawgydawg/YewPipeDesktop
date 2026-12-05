"""Local-only storage (SQLite). Nothing ever leaves the machine."""
from __future__ import annotations

import sqlite3
import threading
import time

from .extractor import Item

SCHEMA = """
CREATE TABLE IF NOT EXISTS subscriptions(
    url TEXT PRIMARY KEY, channel_id TEXT, name TEXT, thumbnail TEXT, added REAL);
CREATE TABLE IF NOT EXISTS history(
    url TEXT PRIMARY KEY, title TEXT, uploader TEXT, uploader_url TEXT,
    thumbnail TEXT, duration INTEGER, watched REAL, position INTEGER DEFAULT 0, views INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS playlists(
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, created REAL);
CREATE TABLE IF NOT EXISTS playlist_items(
    playlist_id INTEGER, url TEXT, title TEXT, uploader TEXT, uploader_url TEXT,
    thumbnail TEXT, duration INTEGER, added REAL,
    PRIMARY KEY(playlist_id, url));
CREATE TABLE IF NOT EXISTS searches(query TEXT PRIMARY KEY, ts REAL);
"""


def _item(row) -> Item:
    return Item(kind="video", url=row["url"], title=row["title"] or "",
                uploader=row["uploader"] or "", uploader_url=row["uploader_url"] or "",
                thumbnail=row["thumbnail"] or "", duration=row["duration"] or 0)


class DB:
    def __init__(self, path: str = ":memory:"):
        self.c = sqlite3.connect(path, check_same_thread=False)
        self.c.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.c.executescript(SCHEMA)
            self.c.commit()

    def _x(self, sql, args=()):
        with self.lock:
            cur = self.c.execute(sql, args)
            self.c.commit()
            return cur

    def _q(self, sql, args=()):
        with self.lock:
            return self.c.execute(sql, args).fetchall()

    # ---- subscriptions
    def subscribe(self, url, name="", channel_id="", thumbnail=""):
        self._x("INSERT OR REPLACE INTO subscriptions VALUES(?,?,?,?,?)",
                (url, channel_id, name, thumbnail, time.time()))

    def unsubscribe(self, url_or_id):
        self._x("DELETE FROM subscriptions WHERE url=? OR channel_id=?", (url_or_id, url_or_id))

    def is_subscribed(self, url_or_id) -> bool:
        if not url_or_id:
            return False
        return bool(self._q("SELECT 1 FROM subscriptions WHERE url=? OR channel_id=?",
                            (url_or_id, url_or_id)))

    def subscriptions(self):
        return self._q("SELECT * FROM subscriptions ORDER BY name COLLATE NOCASE")

    def set_channel_id(self, url, channel_id):
        self._x("UPDATE subscriptions SET channel_id=? WHERE url=?", (channel_id, url))

    # ---- history
    def add_history(self, it: Item):
        self._x("""INSERT INTO history(url,title,uploader,uploader_url,thumbnail,duration,watched,views)
                   VALUES(?,?,?,?,?,?,?,?)
                   ON CONFLICT(url) DO UPDATE SET title=excluded.title, uploader=excluded.uploader,
                   uploader_url=excluded.uploader_url, thumbnail=excluded.thumbnail,
                   duration=excluded.duration, watched=excluded.watched""",
                (it.url, it.title, it.uploader, it.uploader_url, it.thumbnail,
                 it.duration, time.time(), it.views))

    def set_position(self, url, ms):
        self._x("UPDATE history SET position=? WHERE url=?", (int(ms), url))

    def get_position(self, url) -> int:
        r = self._q("SELECT position FROM history WHERE url=?", (url,))
        return r[0][0] if r else 0

    def history(self, limit=500):
        return [_item(r) for r in self._q("SELECT * FROM history ORDER BY watched DESC LIMIT ?", (limit,))]

    def remove_history(self, url):
        self._x("DELETE FROM history WHERE url=?", (url,))

    def clear_history(self):
        self._x("DELETE FROM history")

    # ---- playlists
    def create_playlist(self, name) -> int:
        cur = self._x("INSERT OR IGNORE INTO playlists(name,created) VALUES(?,?)", (name, time.time()))
        if cur.lastrowid and cur.rowcount:
            return cur.lastrowid
        return self._q("SELECT id FROM playlists WHERE name=?", (name,))[0][0]

    def rename_playlist(self, pid, name):
        self._x("UPDATE playlists SET name=? WHERE id=?", (name, pid))

    def delete_playlist(self, pid):
        self._x("DELETE FROM playlist_items WHERE playlist_id=?", (pid,))
        self._x("DELETE FROM playlists WHERE id=?", (pid,))

    def playlists(self):
        return self._q("""SELECT p.id, p.name, COUNT(i.url) AS n,
                          (SELECT thumbnail FROM playlist_items WHERE playlist_id=p.id ORDER BY added LIMIT 1) AS thumb
                          FROM playlists p LEFT JOIN playlist_items i ON i.playlist_id=p.id
                          GROUP BY p.id ORDER BY p.name COLLATE NOCASE""")

    def playlist_name(self, pid) -> str:
        r = self._q("SELECT name FROM playlists WHERE id=?", (pid,))
        return r[0][0] if r else ""

    def playlist_items(self, pid):
        return [_item(r) for r in self._q(
            "SELECT * FROM playlist_items WHERE playlist_id=? ORDER BY added", (pid,))]

    def add_to_playlist(self, pid, it: Item):
        self._x("INSERT OR IGNORE INTO playlist_items VALUES(?,?,?,?,?,?,?,?)",
                (pid, it.url, it.title, it.uploader, it.uploader_url, it.thumbnail, it.duration, time.time()))

    def remove_from_playlist(self, pid, url):
        self._x("DELETE FROM playlist_items WHERE playlist_id=? AND url=?", (pid, url))

    # ---- searches
    def add_search(self, q):
        self._x("INSERT OR REPLACE INTO searches VALUES(?,?)", (q, time.time()))

    def recent_searches(self, prefix="", limit=8):
        return [r[0] for r in self._q(
            "SELECT query FROM searches WHERE query LIKE ? ORDER BY ts DESC LIMIT ?", (prefix + "%", limit))]

    def clear_searches(self):
        self._x("DELETE FROM searches")
