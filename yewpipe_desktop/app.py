from __future__ import annotations

import os
import shutil
import subprocess

from PySide6.QtCore import QPoint, QStringListModel, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QColor, QDesktopServices, QGuiApplication, QIcon, QKeySequence, QPalette, QPixmap, QPainter, QPolygon, QShortcut
from PySide6.QtWidgets import (QApplication, QComboBox, QCompleter, QFileDialog, QFrame, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
                               QMenu, QMessageBox, QPushButton, QStackedWidget, QStatusBar, QToolButton,
                               QVBoxLayout, QWidget)

from . import __version__, extractor, importexport
from .db import DB
from .downloads import DownloadManager
from .extractor import Item
from .models import Thumbs
from .pages import ChannelHeader, DownloadsPage, ListPage, SettingsPage
from .player import PlayerPage
from .settings import Settings, data_dir
from .tasks import run_async
from .util import channel_id_from_url, channel_url, classify_url

NAV = [("nowplaying", "▶  Now Playing"), ("trending", "🔥  Trending"), ("feed", "📰  Feed"), ("subs", "📺  Subscriptions"),
       ("playlists", "📑  Playlists"), ("history", "🕘  History"), ("downloads", "⬇  Downloads"),
       ("settings", "⚙  Settings")]


def app_icon() -> QIcon:
    pm = QPixmap(128, 128)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#2f6f4f"))          # same drawing as data/io.github.dawgydawgydawg.YewPipeDesktop.svg
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(8, 8, 112, 112, 28, 28)
    p.setBrush(QColor("white"))
    p.drawPolygon(QPolygon([QPoint(46, 38), QPoint(46, 94), QPoint(94, 66)]))
    p.setBrush(QColor("#d8392b"))
    p.drawEllipse(QPoint(92, 34), 10, 10)
    p.end()
    return QIcon(pm)


def apply_theme(app: QApplication, theme: str):
    if theme == "system":
        app.setStyle(app.property("_system_style") or "Fusion")
        app.setPalette(app.style().standardPalette())
        return
    app.setStyle("Fusion")
    pal = QPalette()
    if theme == "dark":
        pal.setColor(QPalette.ColorRole.Window, QColor(37, 37, 38))
        pal.setColor(QPalette.ColorRole.WindowText, QColor(230, 230, 230))
        pal.setColor(QPalette.ColorRole.Base, QColor(28, 28, 29))
        pal.setColor(QPalette.ColorRole.AlternateBase, QColor(45, 45, 46))
        pal.setColor(QPalette.ColorRole.Text, QColor(230, 230, 230))
        pal.setColor(QPalette.ColorRole.Button, QColor(52, 52, 54))
        pal.setColor(QPalette.ColorRole.ButtonText, QColor(230, 230, 230))
        pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(52, 52, 54))
        pal.setColor(QPalette.ColorRole.ToolTipText, QColor(230, 230, 230))
        pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(140, 140, 140))
        pal.setColor(QPalette.ColorRole.Link, QColor(110, 170, 255))
    else:
        pal = app.style().standardPalette()
    pal.setColor(QPalette.ColorRole.Highlight, QColor("#cd201f"))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("white"))
    app.setPalette(pal)


class MiniBar(QFrame):
    """Shown while something is playing and the player page is not visible."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setFrameShape(QFrame.Shape.StyledPanel)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 2, 8, 2)
        self.label = QLabel()
        self.label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.label.mousePressEvent = lambda e: win.show_player()
        self.btn = QToolButton()
        self.btn.clicked.connect(win.player.toggle_play)
        close = QToolButton()
        close.setText("✕")
        close.clicked.connect(win.player.stop)
        lay.addWidget(self.btn)
        lay.addWidget(self.label, 1)
        lay.addWidget(close)
        self.hide()

    def refresh(self):
        pl = self.win.player
        self.btn.setText("⏸" if pl.is_playing() else "▶")
        self.label.setText(pl.item.title if pl.item else "")
        self.setVisible(pl.is_active() and self.win.stack.currentWidget() is not pl)


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings, db: DB, app: QApplication):
        super().__init__()
        self.s, self.db, self.qapp = settings, db, app
        self.setWindowTitle("YewPipe Desktop")
        self.setWindowIcon(app_icon())
        self.resize(1180, 760)
        self.thumbs = Thumbs()
        self.downloads = DownloadManager(settings)
        self.history: list = []

        # ---- pages
        self.stack = QStackedWidget()
        self.browse = self._list_page()          # trending / search / channel / playlist ...
        self.feed = self._list_page()
        self.subs = self._list_page()
        self.playlists = self._list_page()
        self.hist = self._list_page()
        self.dl_page = DownloadsPage(self.downloads)
        self.settings_page = SettingsPage(settings, db)
        self.settings_page.changed.connect(self._setting_changed)
        self.player = PlayerPage(settings, db, self.thumbs)
        self.player.openChannel.connect(self.show_channel)
        self.player.subscribeToggled.connect(self._player_subscribe)
        self.player.addToPlaylist.connect(self._playlist_menu)
        self.player.downloadRequested.connect(self.download)
        self.player.fullscreenChanged.connect(self._fullscreen)
        for w in (self.browse, self.feed, self.subs, self.playlists, self.hist, self.dl_page,
                  self.settings_page, self.player):
            self.stack.addWidget(w)
        self.channel_header = ChannelHeader(self.thumbs)
        self.channel_header.toggled.connect(self._header_toggle)
        self._channel_meta = None

        # ---- side nav
        self.nav = QListWidget()
        self.nav.setFixedWidth(176)
        self.nav.setFrameShape(QFrame.Shape.NoFrame)
        self.nav.setStyleSheet("QListWidget::item{padding:9px 8px}")
        for key, label in NAV:
            it = QListWidgetItem(label)
            it.setData(Qt.ItemDataRole.UserRole, key)
            self.nav.addItem(it)
        self.nav.itemClicked.connect(lambda it: self.go_nav(it.data(Qt.ItemDataRole.UserRole)))

        # ---- toolbar: back + search
        bar = QHBoxLayout()
        self.back_b = QToolButton()
        self.back_b.setText("←")
        self.back_b.setToolTip("Back (Alt+Left)")
        self.back_b.clicked.connect(self.back)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search, or paste a video / channel / playlist link…   (Ctrl+L)")
        self.search.setClearButtonEnabled(True)
        self.kind = QComboBox()
        for label, v in (("All", "all"), ("Videos", "video"), ("Channels", "channel"), ("Playlists", "playlist")):
            self.kind.addItem(label, v)
        go = QPushButton("Search")
        go.clicked.connect(self.do_search)
        self.search.returnPressed.connect(self.do_search)
        bar.addWidget(self.back_b)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.kind)
        bar.addWidget(go)
        self.completer_model = QStringListModel()
        comp = QCompleter(self.completer_model, self.search)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setFilterMode(Qt.MatchFlag.MatchContains)
        comp.activated.connect(lambda _: QTimer.singleShot(0, self.do_search))
        self.search.setCompleter(comp)
        self._sugg_timer = QTimer(self, singleShot=True, interval=250)
        self._sugg_timer.timeout.connect(self._fetch_suggestions)
        self.search.textEdited.connect(lambda _: self._sugg_timer.start())

        self.mini = MiniBar(self)
        self.player.infoChanged.connect(self.mini.refresh)
        self.player.infoChanged.connect(self._update_nav_tip)
        self.stack.currentChanged.connect(lambda _: self.mini.refresh())

        self.bar_widget = QWidget()
        bar.setContentsMargins(0, 0, 0, 0)
        self.bar_widget.setLayout(bar)
        right = QVBoxLayout()
        right.addWidget(self.bar_widget)
        right.addWidget(self.stack, 1)
        right.addWidget(self.mini)
        central = QWidget()
        lay = QHBoxLayout(central)
        lay.setContentsMargins(0, 0, 8, 4)
        lay.addWidget(self.nav)
        lay.addLayout(right, 1)
        self.setCentralWidget(central)
        self.setStatusBar(QStatusBar())
        self.downloads.changed.connect(self._dl_changed)

        self._menus()
        QShortcut(QKeySequence("Ctrl+L"), self, activated=lambda: (self.search.setFocus(), self.search.selectAll()))
        QShortcut(QKeySequence("Alt+Left"), self, activated=self.back)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_filter)
        QShortcut(QKeySequence("F5"), self, activated=self._refresh_current)
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=self.close)

        self.go_nav(settings.get("start_page"), push=False)

    # ------------------------------------------------------------------ setup helpers
    def _list_page(self):
        p = ListPage(self.thumbs)
        p.activated.connect(self.open_item)
        p.context.connect(self._context_menu)
        return p

    def _menus(self):
        m = self.menuBar().addMenu("&File")
        for text, fn in (("Import subscriptions…", self.import_subs), ("Export subscriptions…", self.export_subs)):
            m.addAction(text, fn)
        m.addSeparator()
        m.addAction("Open link from clipboard", self.open_clipboard, QKeySequence("Ctrl+Shift+V"))
        m.addAction("Quit", self.close)
        h = self.menuBar().addMenu("&Help")
        h.addAction("About", lambda: QMessageBox.about(
            self, "About YewPipe Desktop",
            f"<b>YewPipe Desktop {__version__}</b><br>An unofficial, privacy-friendly desktop take on "
            "<a href='https://newpipe.net'>NewPipe</a>. Uses yt-dlp; no account, no API keys, "
            "no tracking. All data stays on this computer."))

    # ------------------------------------------------------------------ navigation
    def _push(self, fn):
        self.history.append(fn)
        self.history = self.history[-50:]

    def go(self, fn, push=True):
        if push:
            self._push(fn)
        fn()

    def back(self):
        if len(self.history) > 1:
            self.history.pop()
            self.history[-1]()
        elif self.player.is_active():
            self.show_player()

    def _update_nav_tip(self):
        it = self.nav.item(0)
        title = self.player.item.title if self.player.item else ""
        it.setText("▶  Now Playing" + (" •" if self.player.is_playing() else ""))
        it.setToolTip(title or "Nothing playing")

    def _focus_filter(self):
        w = self.stack.currentWidget()
        if isinstance(w, ListPage):
            w.focus_filter()

    def _refresh_current(self):
        w = self.stack.currentWidget()
        if isinstance(w, ListPage):
            w.reload()

    def _show(self, page, nav_key=None):
        self.stack.setCurrentWidget(page)
        for i in range(self.nav.count()):
            if self.nav.item(i).data(Qt.ItemDataRole.UserRole) == nav_key:
                self.nav.setCurrentRow(i)
                break
        else:
            self.nav.setCurrentRow(-1)
        self.back_b.setEnabled(len(self.history) > 1)

    def go_nav(self, key, push=True):
        self.go(lambda: self._nav(key), push)

    def _nav(self, key):
        n = extractor.backend
        if key == "trending":
            self._start(self.browse, "Trending", lambda c: n.trending(c))
            self.browse.clear_buttons()
        elif key == "feed":
            self._start(self.feed, "Feed", self._feed_fetch, paginated=False,
                        empty="Subscribe to some channels to see their latest videos here.")
            self.feed.clear_buttons()
        elif key == "subs":
            self._start(self.subs, "Subscriptions", self._subs_fetch, paginated=False,
                        empty="No subscriptions yet. Open a channel and press Subscribe, or import a list.")
            self.subs.clear_buttons()
            self.subs.add_button("Import…", self.import_subs)
            self.subs.add_button("Export…", self.export_subs)
        elif key == "playlists":
            self._start(self.playlists, "Playlists", self._playlists_fetch, ctx="playlists", paginated=False,
                        empty="No playlists yet. Use “Add to playlist” on any video.")
            self.playlists.clear_buttons()
            self.playlists.add_button("New playlist", self._new_playlist)
        elif key == "history":
            self._start(self.hist, "Watch history", lambda c: self.db.history(), ctx="history", paginated=False,
                        empty="Nothing watched yet.")
            self.hist.clear_buttons()
        elif key == "nowplaying":
            self._show(self.player, key)
            return
        elif key == "downloads":
            self._show(self.dl_page, key)
            return
        elif key == "settings":
            self._show(self.settings_page, key)
            return
        page = {"trending": self.browse, "feed": self.feed, "subs": self.subs, "playlists": self.playlists,
                "history": self.hist}[key]
        self._show(page, key)

    def _start(self, page, title, fetcher, **kw):
        page.set_header(None)
        page.on_meta = None
        page.load(title, fetcher, **kw)

    def show_player(self):
        """Go to the Now Playing tab (what you play is shown here)."""
        if self.stack.currentWidget() is self.player:
            self._show(self.player, "nowplaying")
        else:
            self.go(lambda: self._show(self.player, "nowplaying"))

    # ------------------------------------------------------------------ fetchers
    def _feed_fetch(self, _count):
        ids = []
        for r in self.db.subscriptions():
            cid = r["channel_id"] or channel_id_from_url(r["url"])
            if not cid:
                try:
                    cid = extractor.backend.resolve_channel(r["url"]).get("channel_id", "")
                    if cid:
                        self.db.set_channel_id(r["url"], cid)
                except Exception:  # noqa: BLE001
                    continue
            ids.append(cid)
        if not ids:
            return []
        items, errors = extractor.backend.feed(ids)
        if errors and not items:
            raise RuntimeError(f"Could not load feeds ({errors[0]})")
        return items[:300]

    def _subs_fetch(self, _count):
        return [Item("channel", r["url"], r["name"] or r["url"], thumbnail=r["thumbnail"] or "")
                for r in self.db.subscriptions()]

    def _playlists_fetch(self, _count):
        return [Item("playlist", f"local:{r['id']}", r["name"], "Local playlist", count=r["n"],
                     thumbnail=r["thumb"] or "") for r in self.db.playlists()]

    # ------------------------------------------------------------------ actions
    def open_item(self, it: Item):
        if it.kind == "video":
            page = self.sender() if isinstance(self.sender(), ListPage) else self.browse
            self.player.play(it, [i for i in page.visible_items() if i.kind == "video"])
            self.show_player()
        elif it.kind == "channel":
            self.show_channel(it.url)
        else:
            self.show_playlist(it)

    def play_all(self, items):
        vids = [i for i in items if i.kind == "video"]
        if vids:
            self.player.play(vids[0], vids)
            self.show_player()

    def show_channel(self, url: str):
        def go():
            self._start(self.browse, "Channel", lambda c: extractor.backend.channel(url, c))
            self.browse.clear_buttons()
            self._channel_meta = None
            self.browse.set_header(self.channel_header)
            self.channel_header.update_meta({"name": "Loading…"}, self.db.is_subscribed(url))
            self.browse.on_meta = self._channel_meta_loaded
            self._show(self.browse)
        self.go(go)

    def _channel_meta_loaded(self, meta):
        self._channel_meta = meta
        self.browse.title.setText(meta.get("name", "Channel"))
        self.channel_header.update_meta(meta, self.db.is_subscribed(meta.get("channel_id") or meta.get("url")))

    def _header_toggle(self):
        m = self._channel_meta
        if m:
            self.toggle_subscription(m.get("url", ""), m.get("name", ""), m.get("channel_id", ""), m.get("avatar", ""))
            self.channel_header.set_subscribed(self.db.is_subscribed(m.get("channel_id") or m.get("url")))

    def show_playlist(self, it: Item):
        def go():
            self.browse.clear_buttons()
            if it.url.startswith("local:"):
                pid = int(it.url[6:])
                self._start(self.browse, it.title, lambda c: self.db.playlist_items(pid),
                            ctx=f"local:{pid}", paginated=False, empty="This playlist is empty.")
                self.browse.add_button("Play all", lambda: self.play_all(self.browse.visible_items()))
            else:
                self._start(self.browse, it.title, lambda c: extractor.backend.playlist(it.url, c))
                self.browse.add_button("Play all", lambda: self.play_all(self.browse.visible_items()))
                self.browse.on_meta = lambda m: self.browse.title.setText(m.get("name", it.title))
            self._show(self.browse)
        self.go(go)

    def do_search(self):
        q = self.search.text().strip()
        if not q:
            return
        link = classify_url(q)
        if link:
            kind, url = link
            if kind == "video":
                self.player.play(Item("video", url, url), None)
                self.show_player()
            elif kind == "channel":
                self.show_channel(url)
            else:
                self.show_playlist(Item("playlist", url, "Playlist"))
            return
        if self.s.get("save_searches"):
            self.db.add_search(q)
        kind = self.kind.currentData()

        def go():
            self.browse.clear_buttons()
            self._start(self.browse, f"Results for “{q}”", lambda c: extractor.backend.search(q, kind, c),
                        empty="No results.")
            self._show(self.browse)
        self.go(go)

    def open_clipboard(self):
        text = QGuiApplication.clipboard().text()
        if classify_url(text):
            self.search.setText(text.strip())
            self.do_search()
        else:
            self.statusBar().showMessage("Clipboard does not contain a link", 3000)

    def _fetch_suggestions(self):
        q = self.search.text().strip()
        if len(q) < 2 or classify_url(q):
            return
        local = self.db.recent_searches(q) if self.s.get("save_searches") else []
        self.completer_model.setStringList(local)

        def done(res):
            seen, out = set(), []
            for s in local + res:
                if s.lower() not in seen:
                    seen.add(s.lower())
                    out.append(s)
            self.completer_model.setStringList(out)
            if self.search.hasFocus() and out:
                self.search.completer().complete()
        run_async(lambda: extractor.backend.suggestions(q), done)

    # ------------------------------------------------------------------ subscriptions
    def toggle_subscription(self, url, name="", channel_id="", thumb=""):
        key = channel_id or channel_id_from_url(url) or url
        if self.db.is_subscribed(key) or self.db.is_subscribed(url):
            self.db.unsubscribe(key)
            self.db.unsubscribe(url)
            self.statusBar().showMessage(f"Unsubscribed from {name or url}", 3000)
            return
        cid = channel_id or channel_id_from_url(url)
        if cid:
            self.db.subscribe(channel_url(cid), name, cid, thumb)
            self.statusBar().showMessage(f"Subscribed to {name or url}", 3000)
        else:
            self.statusBar().showMessage("Resolving channel…")

            def done(meta):
                self.db.subscribe(meta.get("url") or url, meta.get("name") or name, meta.get("channel_id", ""),
                                  meta.get("avatar", ""))
                self.statusBar().showMessage(f"Subscribed to {meta.get('name') or url}", 3000)
                self.player.refresh_sub_state()
            run_async(lambda: extractor.backend.resolve_channel(url), done,
                      lambda e: self.statusBar().showMessage(f"Could not subscribe: {e}", 6000))

    def _player_subscribe(self, s):
        self.toggle_subscription(s.uploader_url or channel_url(s.channel_id), s.uploader, s.channel_id)
        self.player.refresh_sub_state()

    def import_subs(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import subscriptions", "",
                                              "Subscriptions (*.json *.csv);;All files (*)")
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                rows = importexport.parse_import(f.read())
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Import failed", str(e))
            return
        for r in rows:
            if not self.db.is_subscribed(r["url"]):
                self.db.subscribe(r["url"], r["name"], r["channel_id"])
        self.statusBar().showMessage(f"Imported {len(rows)} subscriptions", 5000)
        if self.stack.currentWidget() is self.subs:
            self.subs.reload()

    def export_subs(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export subscriptions", "newpipe_subscriptions.json",
                                              "NewPipe JSON (*.json)")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(importexport.export_newpipe(self.db.subscriptions()))
            self.statusBar().showMessage("Subscriptions exported", 5000)

    # ------------------------------------------------------------------ playlists / downloads
    def _new_playlist(self) -> int | None:
        name, ok = QInputDialog.getText(self, "New playlist", "Name:")
        if ok and name.strip():
            pid = self.db.create_playlist(name.strip())
            if self.stack.currentWidget() is self.playlists:
                self.playlists.reload()
            return pid
        return None

    def _playlist_menu(self, it: Item, pos: QPoint):
        m = QMenu(self)
        for r in self.db.playlists():
            m.addAction(r["name"], lambda pid=r["id"]: self._add_to(pid, it))
        if m.actions():
            m.addSeparator()
        m.addAction("New playlist…", lambda: (lambda pid: pid and self._add_to(pid, it))(self._new_playlist()))
        m.exec(pos)

    def _add_to(self, pid, it):
        self.db.add_to_playlist(pid, it)
        self.statusBar().showMessage(f"Added to “{self.db.playlist_name(pid)}”", 3000)

    def download(self, it: Item, mode="video", height=0):
        self.downloads.start(it.url, it.title, mode, height or self.s.get("default_height"))
        self.statusBar().showMessage(f"Download started: {it.title}", 4000)

    def _dl_changed(self, job):
        if job.status in ("done", "failed"):
            self.statusBar().showMessage(f"Download {job.status}: {job.title}", 6000)

    # ------------------------------------------------------------------ context menu
    def _context_menu(self, it: Item, pos: QPoint, page: ListPage):
        m = QMenu(self)
        if it.kind == "video":
            m.addAction("Play", lambda: self._play_from(page, it))
            m.addAction("Play audio only", lambda: (self.player.play(it, [it], audio_only=True), self.show_player()))
            m.addAction("Play with mpv", lambda: self._mpv(it))
            m.addAction("Add to queue", lambda: self.player.enqueue([it]))
            m.addAction("Add to playlist…", lambda: self._playlist_menu(it, pos))
            d = m.addMenu("Download")
            d.addAction("Video (default quality)", lambda: self.download(it, "video"))
            d.addAction("Audio only", lambda: self.download(it, "audio"))
            ch = it.uploader_url
            if ch:
                m.addSeparator()
                m.addAction(f"Open channel: {it.uploader}", lambda: self.show_channel(ch))
                subbed = self.db.is_subscribed(channel_id_from_url(ch) or ch)
                m.addAction("Unsubscribe" if subbed else "Subscribe",
                            lambda: self.toggle_subscription(ch, it.uploader))
        elif it.kind == "channel":
            m.addAction("Open", lambda: self.show_channel(it.url))
            subbed = self.db.is_subscribed(channel_id_from_url(it.url) or it.url)
            m.addAction("Unsubscribe" if subbed else "Subscribe", lambda: self._toggle_and_refresh(it, page))
        else:
            m.addAction("Open", lambda: self.show_playlist(it))
            if it.url.startswith("local:"):
                pid = int(it.url[6:])
                m.addAction("Rename…", lambda: self._rename_pl(pid, it.title))
                m.addAction("Delete", lambda: (self.db.delete_playlist(pid), page.reload()))
        if page.ctx == "history":
            m.addSeparator()
            m.addAction("Remove from history", lambda: (self.db.remove_history(it.url), page.reload()))
            m.addAction("Clear history", lambda: (self.db.clear_history(), page.reload()))
        if page.ctx.startswith("local:"):
            pid = int(page.ctx[6:])
            m.addSeparator()
            m.addAction("Remove from playlist", lambda: (self.db.remove_from_playlist(pid, it.url), page.reload()))
        if not it.url.startswith("local:"):
            m.addSeparator()
            m.addAction("Copy link", lambda: QGuiApplication.clipboard().setText(it.url))
            m.addAction("Open in browser", lambda: QDesktopServices.openUrl(QUrl(it.url)))
        m.exec(pos)

    def _play_from(self, page, it):
        self.player.play(it, [i for i in page.visible_items() if i.kind == "video"])
        self.show_player()

    def _toggle_and_refresh(self, it, page):
        self.toggle_subscription(it.url, it.title)
        if page is self.subs:
            QTimer.singleShot(100, page.reload)

    def _rename_pl(self, pid, old):
        name, ok = QInputDialog.getText(self, "Rename playlist", "Name:", text=old)
        if ok and name.strip():
            self.db.rename_playlist(pid, name.strip())
            self.playlists.reload()

    def _mpv(self, it):
        self.player.item = it
        self.player.play_external_mpv()

    def _fullscreen(self, on: bool):
        for w in (self.nav, self.bar_widget, self.menuBar(), self.statusBar()):
            w.setVisible(not on)
        self.mini.setVisible(False)
        self.centralWidget().layout().setContentsMargins(0, 0, 0 if on else 8, 0 if on else 4)
        if on:
            self._was_max = self.isMaximized()
            self.showFullScreen()
        else:
            self.showMaximized() if getattr(self, "_was_max", False) else self.showNormal()
            self.mini.refresh()

    def _setting_changed(self, key):
        if key == "theme":
            apply_theme(self.qapp, self.s.get("theme"))
        elif key == "proxy":
            extractor.backend.proxy = self.s.get("proxy")

    def closeEvent(self, e):
        self.player.shutdown()
        super().closeEvent(e)
