from __future__ import annotations

import os

from PySide6.QtCore import QPoint, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListView, QProgressBar,
                               QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .models import SORTS, ItemDelegate, ItemModel, ItemProxy, Thumbs
from .tasks import run_async
from .util import fmt_count


def _bold(label: QLabel, scale=1.0):
    f = QFont(label.font())
    f.setBold(True)
    f.setPointSizeF(f.pointSizeF() * scale)
    label.setFont(f)


class ChannelHeader(QFrame):
    """Avatar, name, subscriber count, subscribe toggle, description."""
    toggled = Signal()

    def __init__(self, thumbs: Thumbs):
        super().__init__()
        self.thumbs = thumbs
        self.avatar_url = ""
        lay = QHBoxLayout(self)
        self.avatar = QLabel()
        self.avatar.setFixedSize(72, 72)
        lay.addWidget(self.avatar)
        col = QVBoxLayout()
        self.name = QLabel()
        _bold(self.name, 1.5)
        self.subs = QLabel()
        self.desc = QLabel()
        self.desc.setWordWrap(True)
        self.desc.setMaximumHeight(48)
        col.addWidget(self.name)
        col.addWidget(self.subs)
        col.addWidget(self.desc)
        lay.addLayout(col, 1)
        self.btn = QPushButton("Subscribe")
        self.btn.clicked.connect(self.toggled)
        lay.addWidget(self.btn, 0, Qt.AlignmentFlag.AlignTop)
        thumbs.loaded.connect(self._refresh_avatar)

    def update_meta(self, meta: dict, subscribed: bool):
        self.name.setText(meta.get("name", ""))
        self.subs.setText(fmt_count(meta.get("subscribers"), "subscribers"))
        self.desc.setText(meta.get("description", "").split("\n")[0][:300])
        self.avatar_url = meta.get("avatar", "")
        self._refresh_avatar()
        self.set_subscribed(subscribed)

    def set_subscribed(self, on: bool):
        self.btn.setText("Unsubscribe" if on else "Subscribe")

    def _refresh_avatar(self):
        pm = self.thumbs.get(self.avatar_url)
        if pm and not pm.isNull():
            self.avatar.setPixmap(pm.scaled(72, 72, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                            Qt.TransformationMode.SmoothTransformation))


class ListPage(QWidget):
    """A titled, paginated list of videos / channels / playlists."""
    activated = Signal(object)
    context = Signal(object, QPoint, object)    # item, global pos, page

    def __init__(self, thumbs: Thumbs, page_size: int = 25):
        super().__init__()
        self.thumbs, self.page_size = thumbs, page_size
        self.ctx = "default"
        self.on_meta = None   # optional callback(meta) for channel/playlist pages
        self.fetcher = None
        self.paginated = True
        self._token = 0
        self.count = page_size

        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.title = QLabel()
        _bold(self.title, 1.4)
        top.addWidget(self.title, 1)
        self.toolbar = QHBoxLayout()
        top.addLayout(self.toolbar)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.reload)
        top.addWidget(self.refresh_btn)
        lay.addLayout(top)
        self.header_box = QVBoxLayout()
        lay.addLayout(self.header_box)
        self.status = QLabel()
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        # ---- filter + sort bar
        self.model = ItemModel()
        self.proxy = ItemProxy()
        self.proxy.setSourceModel(self.model)
        self.filter_bar = QWidget()
        fb = QHBoxLayout(self.filter_bar)
        fb.setContentsMargins(0, 0, 0, 0)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter these results…   (Ctrl+F)")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._filter_changed)
        self.sort_box = QComboBox()
        self.sort_box.addItems(list(SORTS))
        self.sort_box.setToolTip("Sort by")
        self.sort_box.currentTextChanged.connect(self._sort_changed)
        self.count_l = QLabel()
        fb.addWidget(self.filter, 1)
        fb.addWidget(QLabel("Sort:"))
        fb.addWidget(self.sort_box)
        fb.addWidget(self.count_l)
        lay.addWidget(self.filter_bar)
        self.filter_bar.hide()

        self.view = QListView()
        self.view.setModel(self.proxy)
        self.view.setItemDelegate(ItemDelegate(thumbs, self.view))
        self.view.setUniformItemSizes(True)
        self.view.setMouseTracking(True)
        self.view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.setFrameShape(QFrame.Shape.NoFrame)
        self.view.activated.connect(self._activate)
        self.view.doubleClicked.connect(self._activate)
        self.view.customContextMenuRequested.connect(self._ctx)
        lay.addWidget(self.view, 1)
        self.more = QPushButton("Load more")
        self.more.clicked.connect(self._load_more)
        lay.addWidget(self.more)
        thumbs.loaded.connect(self.view.viewport().update)

    # ---- API
    def set_header(self, w: QWidget | None):
        while self.header_box.count():
            old = self.header_box.takeAt(0).widget()
            if old:
                old.setParent(None)
        if w:
            self.header_box.addWidget(w)

    def add_button(self, text, slot):
        b = QPushButton(text)
        b.clicked.connect(slot)
        self.toolbar.addWidget(b)
        return b

    def clear_buttons(self):
        while self.toolbar.count():
            w = self.toolbar.takeAt(0).widget()
            if w:
                w.setParent(None)

    def load(self, title, fetcher, ctx="default", paginated=True, empty="Nothing here yet."):
        self.title.setText(title)
        self.filter.clear()
        self.sort_box.setCurrentIndex(0)
        self.fetcher, self.ctx, self.paginated, self.empty = fetcher, ctx, paginated, empty
        self.count = self.page_size
        self.model.set_items([])
        self._fetch()

    def reload(self):
        if self.fetcher:
            self.count = self.page_size
            self.model.set_items([])
            self._update_status()
            self._fetch()

    def item_at(self, idx):
        return self.model.items[self.proxy.mapToSource(idx).row()]

    def current_item(self):
        idx = self.view.currentIndex()
        return self.item_at(idx) if idx.isValid() else None

    def visible_items(self):
        """Items as currently displayed (filtered and sorted): used for play queues."""
        return [self.item_at(self.proxy.index(r, 0)) for r in range(self.proxy.rowCount())]

    def focus_filter(self):
        if self.filter_bar.isVisible():
            self.filter.setFocus()
            self.filter.selectAll()

    def _filter_changed(self, text):
        self.proxy.set_filter(text)
        self._update_status()

    def _sort_changed(self, label):
        self.proxy.set_sort(label)

    def _update_status(self):
        total, shown = len(self.model.items), self.proxy.rowCount()
        self.filter_bar.setVisible(total > 1 or bool(self.filter.text()))
        self.count_l.setText(f"{shown} of {total}" if shown != total else f"{total} items")
        if total and not shown:
            self.status.setText("No results match the filter.")
            self.status.show()
        elif total:
            self.status.hide()

    # ---- internals
    def _fetch(self):
        self._token += 1
        tok, n, fetch = self._token, self.count, self.fetcher
        self.status.setText("Loading…")
        self.status.show()
        self.more.setEnabled(False)
        run_async(lambda: fetch(n), lambda r: self._done(tok, r), lambda e: self._fail(tok, e))

    def _done(self, tok, res):
        if tok != self._token:
            return
        items, meta = res if isinstance(res, tuple) else (res, None)
        have = len(self.model.items)
        self.model.append(items[have:])
        if meta is not None and self.on_meta:
            self.on_meta(meta)
        self.more.setEnabled(True)
        self.more.setVisible(self.paginated and len(items) >= self.count and bool(items))
        self.status.setVisible(not self.model.items)
        self.status.setText(self.empty if not self.model.items else "")
        self._update_status()

    def _fail(self, tok, err):
        if tok != self._token:
            return
        self.more.setEnabled(True)
        self.status.show()
        self.status.setText(f"⚠ {err}")

    def _load_more(self):
        self.count += self.page_size
        self._fetch()

    def _activate(self, idx):
        self.activated.emit(self.item_at(idx))

    def _ctx(self, pos):
        idx = self.view.indexAt(pos)
        if idx.isValid():
            self.view.setCurrentIndex(idx)
            self.context.emit(self.item_at(idx), self.view.viewport().mapToGlobal(pos), self)


class DownloadsPage(QWidget):
    def __init__(self, mgr):
        super().__init__()
        self.mgr, self.rows = mgr, {}
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        t = QLabel("Downloads")
        _bold(t, 1.4)
        top.addWidget(t, 1)
        for text, slot in (("Open folder", self.open_folder), ("Cancel selected", self.cancel_sel),
                           ("Clear finished", self.clear_done)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            top.addWidget(b)
        lay.addLayout(top)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Title", "Type", "Progress", "Status"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.doubleClicked.connect(self._open_file)
        lay.addWidget(self.table)
        mgr.added.connect(self._add)
        mgr.changed.connect(self._update)

    def _add(self, job):
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.rows[job.id] = r
        self.table.setItem(r, 0, QTableWidgetItem(job.title))
        self.table.item(r, 0).setData(Qt.ItemDataRole.UserRole, job.id)
        self.table.setItem(r, 1, QTableWidgetItem(job.label))
        bar = QProgressBar()
        bar.setRange(0, 100)
        self.table.setCellWidget(r, 2, bar)
        self.table.setItem(r, 3, QTableWidgetItem(job.status))

    def _row_of(self, job_id):
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) == job_id:
                return r
        return -1

    def _update(self, job):
        r = self._row_of(job.id)
        if r < 0:
            return
        self.table.cellWidget(r, 2).setValue(int(job.progress))
        self.table.item(r, 3).setText(job.status + (f": {job.error}" if job.error else ""))

    def _selected_job(self):
        r = self.table.currentRow()
        if r < 0:
            return None
        jid = self.table.item(r, 0).data(Qt.ItemDataRole.UserRole)
        return next((j for j in self.mgr.jobs if j.id == jid), None)

    def cancel_sel(self):
        j = self._selected_job()
        if j:
            self.mgr.cancel(j)

    def clear_done(self):
        for r in reversed(range(self.table.rowCount())):
            jid = self.table.item(r, 0).data(Qt.ItemDataRole.UserRole)
            j = next((j for j in self.mgr.jobs if j.id == jid), None)
            if j and j.status in ("done", "failed", "cancelled"):
                self.table.removeRow(r)
                self.mgr.jobs.remove(j)

    def open_folder(self):
        d = self.mgr.settings.get("download_dir")
        os.makedirs(d, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(d))

    def _open_file(self, _):
        j = self._selected_job()
        if j and j.status == "done" and j.path and os.path.exists(j.path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(j.path))


class SettingsPage(QWidget):
    changed = Signal(str)

    def __init__(self, settings, db):
        super().__init__()
        self.s, self.db = settings, db
        lay = QVBoxLayout(self)
        t = QLabel("Settings")
        _bold(t, 1.4)
        lay.addWidget(t)
        form = QFormLayout()
        lay.addLayout(form)

        def combo(key, options):
            c = QComboBox()
            for label, val in options:
                c.addItem(label, val)
            c.setCurrentIndex(max(c.findData(settings.get(key)), 0))
            c.currentIndexChanged.connect(lambda _=0, c=c, k=key: self._set(k, c.currentData()))
            return c

        def check(key, text):
            c = QCheckBox(text)
            c.setChecked(settings.get(key))
            c.toggled.connect(lambda v, k=key: self._set(k, v))
            return c

        form.addRow("Start page", combo("start_page", [("Trending", "trending"), ("Feed", "feed"),
                                                       ("Subscriptions", "subs"), ("History", "history")]))
        form.addRow("Theme", combo("theme", [("Follow system", "system"), ("Light", "light"), ("Dark", "dark")]))
        form.addRow("Default resolution", combo("default_height", [(f"{h}p", h) for h in (1080, 720, 480, 360, 240)]))
        form.addRow("Video engine (restart to apply)", combo("engine", [("Automatic (libmpv if installed)", "auto"),
                                                                  ("libmpv, OpenGL - all qualities", "mpv"),
                                                                  ("libmpv, software rendering (if video stays black)", "mpv-sw"),
                                                                  ("Qt Multimedia - combined streams only", "qt")]))
        form.addRow("Audio download format", combo("audio_format", [("m4a (no re-encode)", "m4a"), ("mp3", "mp3"),
                                                                       ("opus", "opus")]))
        form.addRow("", check("autoplay_next", "Play next item of the queue automatically"))
        form.addRow("", check("resume_position", "Resume videos where I left off"))
        form.addRow("", check("save_history", "Save watch history"))
        form.addRow("", check("save_searches", "Save search history (used for suggestions)"))
        d = QHBoxLayout()
        self.dir = QLineEdit(settings.get("download_dir"))
        self.dir.editingFinished.connect(lambda: self._set("download_dir", self.dir.text()))
        b = QPushButton("Browse…")
        b.clicked.connect(self._browse)
        d.addWidget(self.dir, 1)
        d.addWidget(b)
        form.addRow("Download folder", d)
        self.proxy = QLineEdit(settings.get("proxy"))
        self.proxy.setPlaceholderText("e.g. socks5://127.0.0.1:9050 (Tor) - empty for none")
        self.proxy.editingFinished.connect(lambda: self._set("proxy", self.proxy.text().strip()))
        form.addRow("Network proxy", self.proxy)

        row = QHBoxLayout()
        for text, fn in (("Clear watch history", db.clear_history), ("Clear search history", db.clear_searches)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        lay.addStretch()

    def _set(self, k, v):
        self.s.set(k, v)
        self.changed.emit(k)

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Download folder", self.dir.text())
        if d:
            self.dir.setText(d)
            self._set("download_dir", d)
