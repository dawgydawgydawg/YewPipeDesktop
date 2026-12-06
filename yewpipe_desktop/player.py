from __future__ import annotations

import html
import re
import shutil
import subprocess
from datetime import datetime

from PySide6.QtCore import QPoint, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QCursor, QDesktopServices, QGuiApplication, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QHBoxLayout, QLabel, QListWidget, QMenu, QMessageBox, QPushButton,
                               QSizeGrip, QSlider, QSplitter, QStackedWidget, QTextBrowser, QToolButton,
                               QVBoxLayout, QWidget)

from . import extractor
from .engines import MpvEngine, QtEngine, make_engine
from .extractor import Format, Item, Stream
from .tasks import run_async
from .util import fmt_count, fmt_date, fmt_duration, fmt_ms

LINK = re.compile(r"(https?://[^\s<]+)")


def linkify(text: str) -> str:
    return LINK.sub(r'<a href="\1">\1</a>', html.escape(text)).replace("\n", "<br>")


def long_date(value: str) -> str:
    try:
        return datetime.strptime(value[:8], "%Y%m%d").strftime("%d %b %Y") if re.match(r"\d{8}", value) \
            else datetime.fromisoformat(value.replace("Z", "+00:00")).strftime("%d %b %Y")
    except ValueError:
        return value


class PopupWindow(QWidget):
    """Small always-on-top video window (NewPipe's 'popup player'); Qt engine only."""
    closed = Signal()

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint)
        from PySide6.QtMultimediaWidgets import QVideoWidget
        self.video = QVideoWidget()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.video)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch()
        row.addWidget(QSizeGrip(self))
        lay.addLayout(row)
        self.resize(400, 240)
        self._drag = None

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        self._drag = None

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()

    def closeEvent(self, e):
        self.closed.emit()
        super().closeEvent(e)


def _btn(text, tip, slot=None):
    b = QToolButton()
    b.setText(text)
    b.setToolTip(tip)
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if slot:
        b.clicked.connect(slot)
    return b


def _vrank(f: Format):
    codec = 2 if f.vcodec.startswith("avc1") else 1 if f.vcodec.startswith(("vp9", "vp09")) else 0
    return (f.height, codec, f.fps)


class PlayerPage(QWidget):
    OSD_HIDE_MS = 2500
    openChannel = Signal(str)
    subscribeToggled = Signal(object)       # Stream
    addToPlaylist = Signal(object, QPoint)  # Item, global pos
    downloadRequested = Signal(object, str, int)
    fullscreenChanged = Signal(bool)
    infoChanged = Signal()

    def __init__(self, settings, db, thumbs):
        super().__init__()
        self.settings, self.db, self.thumbs = settings, db, thumbs
        self.item: Item | None = None
        self.stream: Stream | None = None
        self.queue: list[Item] = []
        self.qindex = -1
        self._token = 0
        self._popup: PopupWindow | None = None
        self._fullscreen = False
        self._cover_url = ""

        self.cover = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.cover.setStyleSheet("background:#000;color:#ccc")
        self.surface = QStackedWidget()
        self.surface.addWidget(self.cover)
        self.engine = None

        # ---- controls
        self.prev_b = _btn("⏮", "Previous (Shift+P)", self.prev)
        self.play_b = _btn("▶", "Play / pause (Space)", self.toggle_play)
        self.next_b = _btn("⏭", "Next (Shift+N)", self.next)
        self.pos_l = QLabel("0:00")
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.dur_l = QLabel("0:00")
        self.vol = QSlider(Qt.Orientation.Horizontal)
        self.vol.setRange(0, 100)
        self.vol.setValue(80)
        self.vol.setMaximumWidth(90)
        self.vol.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.speed = QComboBox()
        for s in (0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0):
            self.speed.addItem(f"{s:g}×", s)
        self.speed.setCurrentIndex(2)
        self.speed.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.quality = QComboBox()
        self.quality.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.audio_b = _btn("♪", "Audio only (background) mode")
        self.audio_b.setCheckable(True)
        self.popup_b = _btn("⧉", "Popup player", self.toggle_popup)
        self.full_b = _btn("⛶", "Fullscreen (F)", self.toggle_fullscreen)
        self.mpv_b = _btn("mpv ↗", "Open in a separate mpv window", self.play_external_mpv)

        self.controls = QWidget()
        ctl = QHBoxLayout(self.controls)
        ctl.setContentsMargins(0, 0, 0, 0)
        for w in (self.prev_b, self.play_b, self.next_b, self.pos_l, self.slider, self.dur_l, self.vol,
                  self.speed, self.quality, self.audio_b, self.popup_b, self.full_b, self.mpv_b):
            ctl.addWidget(w, 1 if w is self.slider else 0)

        # ---- info
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        f = self.title.font()
        f.setBold(True)
        f.setPointSizeF(f.pointSizeF() * 1.3)
        self.title.setFont(f)
        self.channel_b = QPushButton()
        self.channel_b.setFlat(True)
        self.channel_b.setCursor(Qt.CursorShape.PointingHandCursor)
        self.channel_b.clicked.connect(lambda: self.stream and self.stream.uploader_url and
                                       self.openChannel.emit(self.stream.uploader_url))
        self.meta = QLabel()
        self.meta.setWordWrap(True)
        self.meta2 = QLabel()
        self.meta2.setWordWrap(True)
        self.meta2.setStyleSheet("color:gray")
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setStyleSheet("color:#c77")
        self.sub_b = QPushButton("Subscribe")
        self.sub_b.clicked.connect(lambda: self.stream and self.subscribeToggled.emit(self.stream))
        self.pl_b = QPushButton("Add to playlist")
        self.pl_b.clicked.connect(lambda: self.item and self.addToPlaylist.emit(
            self.item, self.pl_b.mapToGlobal(QPoint(0, self.pl_b.height()))))
        self.dl_b = QPushButton("Download ▾")
        self.dl_b.clicked.connect(self._download_menu)
        self.web_b = QPushButton("Open in browser")
        self.web_b.clicked.connect(lambda: self.item and QDesktopServices.openUrl(QUrl(self.item.url)))
        self.copy_b = QPushButton("Copy link")
        self.copy_b.clicked.connect(lambda: self.item and QGuiApplication.clipboard().setText(self.item.url))
        acts = QHBoxLayout()
        acts.addWidget(self.channel_b)
        acts.addStretch()
        for b in (self.sub_b, self.pl_b, self.dl_b, self.web_b, self.copy_b):
            acts.addWidget(b)
        self.desc = QTextBrowser()
        self.desc.setOpenExternalLinks(True)

        self.info = QWidget()
        il = QVBoxLayout(self.info)
        il.setContentsMargins(0, 0, 0, 0)
        for w in (self.notice, self.title, self.meta, self.meta2):
            il.addWidget(w)
        il.addLayout(acts)
        il.addWidget(self.desc, 1)

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(self.surface, 3)
        ll.addWidget(self.controls)
        ll.addWidget(self.info, 2)

        # ---- queue
        self.queue_panel = QWidget()
        rl = QVBoxLayout(self.queue_panel)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(QLabel("<b>Play queue</b>"))
        self.queue_l = QListWidget()
        self.queue_l.itemActivated.connect(lambda it: self.play_index(self.queue_l.row(it)))
        rl.addWidget(self.queue_l, 1)
        clr = QPushButton("Clear queue")
        clr.clicked.connect(self.clear_queue)
        rl.addWidget(clr)
        self.queue_panel.setMinimumWidth(180)

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(self.queue_panel)
        split.setStretchFactor(0, 4)
        split.setSizes([800, 240])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)
        self._left_layout = ll

        # ---- fullscreen overlay: in fullscreen the video fills the whole screen and the controls float
        # over it, translucent, while the mouse moves; they and the cursor hide after OSD_HIDE_MS of stillness
        self.osd = QFrame(self)
        self.osd.setObjectName("osd")
        self.osd.setStyleSheet(
            "#osd { background: rgba(0, 0, 0, 150); }"
            "#osd QLabel { color: #eee; background: transparent; }"
            "#osd QToolButton { color: #eee; background: transparent; border: none; padding: 4px 6px; }"
            "#osd QToolButton:hover, #osd QToolButton:checked { background: rgba(255, 255, 255, 40); border-radius: 4px; }")
        ol = QVBoxLayout(self.osd)
        ol.setContentsMargins(16, 8, 16, 10)
        self.osd_title = QLabel()
        f = self.osd_title.font()
        f.setBold(True)
        self.osd_title.setFont(f)
        ol.addWidget(self.osd_title)
        self.osd.hide()
        self._osd_timer = QTimer(self, singleShot=True, interval=self.OSD_HIDE_MS)
        self._osd_timer.timeout.connect(self._osd_hide)
        self._mouse_poll = QTimer(self, interval=150)     # works whatever widget the video engine uses
        self._mouse_poll.timeout.connect(self._osd_poll)
        self._last_cursor = None
        self._cursor_hidden = False

        # ---- wiring
        self.slider.sliderMoved.connect(lambda ms: self.engine.seek(ms))
        self.slider.actionTriggered.connect(lambda _: self.engine.seek(self.slider.sliderPosition()))
        self.vol.valueChanged.connect(lambda v: self.engine.set_volume(v / 100))
        self.speed.currentIndexChanged.connect(lambda _: self.engine.set_rate(self.speed.currentData()))
        self.quality.activated.connect(self._quality_picked)
        self.audio_b.toggled.connect(self._audio_toggled)
        self.thumbs.loaded.connect(self._cover_refresh)

        self._save_timer = QTimer(self, interval=5000)
        self._save_timer.timeout.connect(self._save_position)
        self._save_timer.start()

        ctx = Qt.ShortcutContext.WidgetWithChildrenShortcut
        for key, fn in (("Space", self.toggle_play), ("K", self.toggle_play), ("F", self.toggle_fullscreen),
                        ("Escape", self.exit_fullscreen), ("M", lambda: self.engine.toggle_mute()),
                        ("Left", lambda: self.seek(-10000)), ("Right", lambda: self.seek(10000)),
                        ("J", lambda: self.seek(-10000)), ("L", lambda: self.seek(10000)),
                        ("Up", lambda: self.vol.setValue(self.vol.value() + 5)),
                        ("Down", lambda: self.vol.setValue(self.vol.value() - 5)),
                        ("Shift+N", self.next), ("Shift+P", self.prev)):
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(ctx)
            sc.activated.connect(fn)
            sc.activated.connect(self._osd_poke)
        self._attach_engine(make_engine(settings.get("engine"), settings.get("proxy")))
        self._update_nav()
        self._show_idle()

    def _show_idle(self):
        self.title.setText("Nothing playing yet")
        self.meta.setText("Pick a video from Trending, Search, your Feed or a playlist; it will play here.")
        self.meta2.clear()
        self.channel_b.setText("")
        self.desc.clear()
        self.notice.clear()
        self.quality.clear()
        self.pos_l.setText("0:00")
        self.dur_l.setText("0:00")
        self.slider.setValue(0)
        self._set_cover("")
        self._show_surface(True)
        self.cover.setText("Nothing playing")
        self.refresh_sub_state()

    def _attach_engine(self, e):
        """Install a playback engine. Engine signals go to bound methods so that events coming from
        mpv's thread are delivered on the GUI thread."""
        self.engine = e
        self.video = e.widget()
        self.video.doubleClicked.connect(self.toggle_fullscreen)
        self.video.clicked.connect(self.toggle_play)
        self.surface.insertWidget(0, self.video)
        e.positionChanged.connect(self._on_pos)
        e.durationChanged.connect(self._on_dur)
        e.playingChanged.connect(self._on_playing)
        e.ended.connect(self._on_ended)
        e.error.connect(self._on_error)
        e.set_volume(self.vol.value() / 100)
        self.popup_b.setEnabled(e.supports_popup)
        self.popup_b.setToolTip("Popup player" if e.supports_popup else
                                "Popup player needs the Qt engine (Settings → Video engine)")

    def _fallback_engine(self):
        """OpenGL is unusable: try libmpv's software renderer first, then Qt Multimedia."""
        old = self.engine
        pos = old.position()
        nxt, why = None, ""
        if old.name == "mpv" and old.render == "gl":
            try:
                nxt = MpvEngine(self.settings.get("proxy"), "sw")
                why = "OpenGL is unavailable; using libmpv software rendering."
            except Exception:  # noqa: BLE001
                nxt = None
        if nxt is None:
            nxt = QtEngine()
            why = "libmpv could not start; using the built-in Qt engine (combined streams only)."
        self.surface.removeWidget(old.widget())
        old.shutdown()
        old.widget().deleteLater()
        self._attach_engine(nxt)
        self.notice.setText(why)
        if self.stream:
            self.quality.clear()
            for label, kind, vf, af in self._entries(self.stream):
                self.quality.addItem(label, (kind, vf, af))
            if self.quality.count():
                self._choose_default(pos)

    # ------------------------------------------------------------------ queue
    def clear_queue(self):
        keep = self.item
        self.queue = [keep] if keep else []
        self.qindex = 0 if keep else -1
        self._refresh_queue()

    def enqueue(self, items):
        self.queue += [i for i in items if i.kind == "video"]
        self._refresh_queue()

    def _refresh_queue(self):
        self.queue_l.clear()
        for n, it in enumerate(self.queue):
            self.queue_l.addItem(("▶ " if n == self.qindex else "   ") + it.title)
        self._update_nav()

    def _update_nav(self):
        self.prev_b.setEnabled(self.qindex > 0)
        self.next_b.setEnabled(0 <= self.qindex < len(self.queue) - 1)

    def next(self):
        if self.qindex < len(self.queue) - 1:
            self.play_index(self.qindex + 1)

    def prev(self):
        if self.qindex > 0:
            self.play_index(self.qindex - 1)

    def play_index(self, i):
        if 0 <= i < len(self.queue):
            self.qindex = i
            self._start(self.queue[i])

    # ------------------------------------------------------------------ loading
    def play(self, item: Item, queue: list[Item] | None = None, audio_only: bool = False):
        if queue is not None:
            self.queue = [i for i in queue if i.kind == "video"]
            self.qindex = next((n for n, q in enumerate(self.queue) if q.url == item.url), -1)
            if self.qindex < 0:
                self.queue.insert(0, item)
                self.qindex = 0
        else:
            idx = next((n for n, q in enumerate(self.queue) if q.url == item.url), -1)
            if idx < 0:
                self.queue.append(item)
                idx = len(self.queue) - 1
            self.qindex = idx
        if audio_only:
            self.audio_b.blockSignals(True)
            self.audio_b.setChecked(True)
            self.audio_b.blockSignals(False)
            self._show_surface(True)
        self._start(item)

    def _start(self, item: Item):
        self._save_position()
        self._token += 1
        tok = self._token
        self.item, self.stream = item, None
        self.engine.stop()
        self.title.setText(item.title)
        self.channel_b.setText(item.uploader)
        self.meta.setText("Loading…")
        self.meta2.clear()
        self.notice.clear()
        self.desc.clear()
        self.quality.clear()
        self._set_cover(item.thumbnail)
        self._refresh_queue()
        self.infoChanged.emit()
        run_async(lambda: extractor.backend.stream(item.url), lambda s: self._on_stream(tok, s),
                  lambda e: self._on_load_error(tok, e))

    def _on_load_error(self, tok, err):
        if tok != self._token:
            return
        self.meta.setText("")
        self.notice.setText(f"⚠ Could not load video: {err}")
        self.infoChanged.emit()

    def _entries(self, s: Stream):
        """Quality list: (label, kind, video Format|None, audio Format|None)."""
        audio = s.audio[0] if s.audio else None
        out = []
        if self.engine.can_play_split_streams:
            best = {}
            for f in s.video:
                if f.height and (f.height not in best or _vrank(f) > _vrank(best[f.height])):
                    best[f.height] = f
            for f in s.muxed:   # combined streams are used only for heights with no separate stream
                if f.height not in best or not audio:
                    best.setdefault(f.height, f)
            for h in sorted(best, reverse=True):
                f = best[h]
                joined = audio if (f.acodec == "none") else None
                out.append((f.label, "v", f, joined))
        else:
            out = [(f.label, "v", f, None) for f in s.muxed]
        if audio:
            out.append(("Audio only", "a", None, audio))
        return out

    def _on_stream(self, tok, s: Stream):
        if tok != self._token:
            return
        self.stream = s
        old = self.item
        self.item = Item("video", old.url, s.title or old.title, s.uploader, s.uploader_url, s.duration,
                         s.views, s.thumbnail or old.thumbnail, s.upload_date)
        if 0 <= self.qindex < len(self.queue):
            self.queue[self.qindex] = self.item
        self.title.setText(s.title)
        self.osd_title.setText(s.title)
        self.channel_b.setText(s.uploader + (f"  ·  {fmt_count(s.followers, 'subscribers')}" if s.followers else ""))
        self._show_meta(s)
        self.desc.setHtml(linkify(s.description))
        self._set_cover(self.item.thumbnail)
        self.refresh_sub_state()
        if self.settings.get("save_history"):
            self.db.add_history(self.item)
        self._refresh_queue()

        entries = self._entries(s)
        for label, kind, vf, af in entries:
            self.quality.addItem(label, (kind, vf, af))
        if not entries:
            self.notice.setText("No playable streams found.")
            return
        if not any(e[1] == "v" for e in entries) and s.heights:
            if self.engine.can_play_split_streams:
                self.notice.setText("No video stream could be read for this video; playing audio only.")
            else:
                self.notice.setText(
                    "The built-in Qt engine can only play combined audio+video streams, and YouTube offers none "
                    "for this video, so only audio is played. Install libmpv (sudo apt install libmpv2) and "
                    "restart for full video, or use “mpv ↗”.")
            self._set_audio_mode(True)
        elif not self.engine.can_play_split_streams and s.heights and s.muxed and s.heights[0] > s.muxed[0].height:
            self.notice.setText(f"Built-in Qt engine: up to {s.muxed[0].height}p. Install libmpv for up to "
                                f"{s.heights[0]}p.")
        start = 0
        if self.settings.get("resume_position"):
            pos = self.db.get_position(self.item.url)
            if pos > 5000 and (not s.duration or pos < s.duration * 1000 - 10000):
                start = pos
        self._choose_default(start)
        self.infoChanged.emit()

    def _show_meta(self, s: Stream):
        parts = []
        if s.upload_date:
            parts.append(f"Published {long_date(s.upload_date)} ({fmt_date(s.upload_date)})")
        parts += [fmt_count(s.views, "views"), fmt_count(s.likes, "likes"), fmt_duration(s.duration)]
        if s.is_live:
            parts.append("🔴 LIVE")
        self.meta.setText("  ·  ".join(p for p in parts if p))
        extra = []
        if s.categories:
            extra.append(", ".join(s.categories))
        if s.tags:
            extra.append("#" + " #".join(t.replace(" ", "") for t in s.tags[:8]))
        if s.heights:
            extra.append("up to " + f"{s.heights[0]}p")
        self.meta2.setText("  ·  ".join(extra))

    def _set_audio_mode(self, on):
        self.audio_b.blockSignals(True)
        self.audio_b.setChecked(on)
        self.audio_b.blockSignals(False)
        self._show_surface(on)

    def _choose_default(self, start=0):
        want = self.settings.get("default_height")
        idx = self._find_kind("a") if self.audio_b.isChecked() else -1
        if idx < 0:
            vids = [(i, self.quality.itemData(i)[1].height) for i in range(self.quality.count())
                    if self.quality.itemData(i)[0] == "v"]
            ok = [v for v in vids if v[1] <= want]
            idx = (ok[0][0] if ok else vids[-1][0]) if vids else self._find_kind("a")
        self.quality.setCurrentIndex(idx)
        self._apply(self.quality.itemData(idx), start)

    def _find_kind(self, kind):
        return next((i for i in range(self.quality.count()) if self.quality.itemData(i)[0] == kind), -1)

    def _apply(self, data, start=0):
        kind, vf, af = data
        self._show_surface(kind == "a" or self.audio_b.isChecked())
        self.engine.set_rate(self.speed.currentData())
        self.engine.load(vf.url if vf else None, af.url if af else None, start,
                         self.stream.headers if self.stream else None)

    def _quality_picked(self, i):
        data = self.quality.itemData(i)
        if data:
            if data[0] == "v":
                self._set_audio_mode(False)
            self._apply(data, self.engine.position())

    def _audio_toggled(self, on):
        if not self.stream or not self.quality.count():
            self._show_surface(on)
            return
        pos = self.engine.position()
        a = self._find_kind("a")
        if on and a >= 0:
            self.quality.setCurrentIndex(a)
            self._apply(self.quality.itemData(a), pos)
        elif not on:
            self._choose_default(pos)

    def _show_surface(self, cover: bool):
        self.surface.setCurrentIndex(1 if cover else 0)

    def play_external_mpv(self):
        if not self.item:
            return
        exe = shutil.which("mpv")
        if not exe:
            QMessageBox.information(self, "mpv not found",
                                    "Install mpv (e.g. `sudo apt install mpv`) to use the external player.")
            return
        h = self.settings.get("default_height")
        cmd = [exe, f"--ytdl-format=bv*[height<={h}]+ba/b[height<={h}]/b", "--force-media-title=" + self.item.title]
        if extractor.backend.proxy:
            cmd.append("--ytdl-raw-options=proxy=" + extractor.backend.proxy)
        pos = self.engine.position()
        if pos > 3000:
            cmd.append(f"--start={pos / 1000:.0f}")
        self.engine.pause()
        subprocess.Popen(cmd + [self.item.url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ------------------------------------------------------------------ engine events
    def toggle_play(self):
        self.engine.toggle()

    def seek(self, delta):
        self.engine.seek(max(0, min(self.engine.position() + delta, self.engine.duration() or 10 ** 9)))

    def _on_pos(self, p):
        if not self.slider.isSliderDown():
            self.slider.setValue(p)
        self.pos_l.setText(fmt_ms(p))

    def _on_dur(self, d):
        self.slider.setRange(0, d)
        self.dur_l.setText(fmt_ms(d))

    def _on_playing(self, playing):
        self.play_b.setText("⏸" if playing else "▶")
        self.infoChanged.emit()

    def _on_ended(self):
        if self.item:
            self.db.set_position(self.item.url, 0)
        if self.settings.get("autoplay_next"):
            self.next()

    def _on_error(self, msg):
        if self.engine.name == "mpv" and self.engine.gl.ctx is None:
            self._fallback_engine()
            return
        self.notice.setText(f"⚠ Playback error: {msg}. Try another quality, or “mpv ↗”.")

    def _save_position(self):
        if self.item and self.settings.get("save_history") and self.engine.position() > 0 \
                and self.engine.has_media():
            self.db.set_position(self.item.url, self.engine.position())

    def stop(self):
        self._save_position()
        self.engine.stop()
        self.item = self.stream = None
        self._token += 1            # drop any stream lookup still in flight
        self._show_idle()
        self.infoChanged.emit()

    def shutdown(self):
        self._save_position()
        if self._popup:
            self._popup.close()
        self.engine.shutdown()

    # ------------------------------------------------------------------ fullscreen / popup
    def toggle_fullscreen(self):
        self.set_fullscreen(not self._fullscreen)

    def exit_fullscreen(self):
        if self._fullscreen:
            self.set_fullscreen(False)

    def set_fullscreen(self, on: bool):
        self._fullscreen = on
        self.info.setVisible(not on)
        self.queue_panel.setVisible(not on)
        # Qt Multimedia draws video in a native window that nothing can be drawn over, so with that
        # engine the controls stay below the video
        overlay = on and self.engine.name != "qt"
        if overlay and not self._osd_active():
            self._left_layout.removeWidget(self.controls)
            self.osd.layout().addWidget(self.controls)
            self.osd_title.setText(self.title.text())
            self._last_cursor = None
            self._mouse_poll.start()
            self._osd_show()                # briefly on entering, so the controls can be found
        elif not overlay and self._osd_active():
            self._mouse_poll.stop()
            self._osd_timer.stop()
            self.osd.hide()
            self._show_cursor()
            self.osd.layout().removeWidget(self.controls)
            self._left_layout.insertWidget(1, self.controls)
            self.controls.show()
        self.full_b.setToolTip("Leave fullscreen (F or Esc)" if on else "Fullscreen (F)")
        self.fullscreenChanged.emit(on)

    # ---- fullscreen overlay
    def _osd_active(self) -> bool:
        return self.controls.parent() is self.osd

    def _place_osd(self):
        h = self.osd.sizeHint().height()
        self.osd.setGeometry(0, self.height() - h, self.width(), h)
        self.osd.raise_()

    def _osd_show(self):
        if not self._osd_active():
            return
        self.osd_title.setText(self.title.text())
        self._place_osd()
        self.osd.show()
        self._show_cursor()
        self._osd_timer.start()

    def _osd_hide(self):
        if not self._osd_active():
            return
        over = self.osd.rect().contains(self.osd.mapFromGlobal(QCursor.pos()))
        if over or QApplication.activePopupWidget() is not None or self.slider.isSliderDown():
            self._osd_timer.start()         # in use: keep it up
            return
        self.osd.hide()
        if not self._cursor_hidden:
            QApplication.setOverrideCursor(QCursor(Qt.CursorShape.BlankCursor))
            self._cursor_hidden = True

    def _show_cursor(self):
        if self._cursor_hidden:
            QApplication.restoreOverrideCursor()
            self._cursor_hidden = False

    def _osd_poll(self):
        pos = QCursor.pos()
        if pos != self._last_cursor:
            moved = self._last_cursor is not None
            self._last_cursor = pos
            if moved:
                self._osd_show()

    def _osd_poke(self):
        if self._osd_active():
            self._osd_show()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._osd_active():
            self._place_osd()

    def toggle_popup(self):
        if not self.engine.supports_popup:
            return
        if self._popup is None:
            self._popup = PopupWindow()
            self._popup.closed.connect(self._popup_closed)
            self.engine.attach_video(self._popup.video)
            self._popup.show()
            self.cover.setText("Playing in popup window")
            self.cover.setPixmap(QPixmap())
            self._show_surface(True)
        else:
            self._popup.close()

    def _popup_closed(self):
        self.engine.attach_video(None)
        self._popup = None
        self._cover_refresh()
        self._show_surface(self.audio_b.isChecked())

    # ------------------------------------------------------------------ misc UI
    def _set_cover(self, url):
        self._cover_url = url
        self._cover_refresh()

    def _cover_refresh(self):
        pm = self.thumbs.get(self._cover_url)
        if self._popup:
            return
        if pm and not pm.isNull():
            self.cover.setPixmap(pm.scaled(self.cover.size().boundedTo(pm.size() * 2),
                                           Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        else:
            self.cover.setText("♪")

    def refresh_sub_state(self):
        s = self.stream
        on = bool(s) and self.db.is_subscribed(s.channel_id or s.uploader_url)
        self.sub_b.setText("Unsubscribe" if on else "Subscribe")
        self.sub_b.setEnabled(bool(s and (s.channel_id or s.uploader_url)))

    def _download_menu(self):
        if not self.stream:
            return
        m = QMenu(self)
        for h in self.stream.heights or [0]:
            m.addAction(f"Video {h}p" if h else "Video (best)",
                        lambda h=h: self.downloadRequested.emit(self.item, "video", h))
        m.addSeparator()
        m.addAction("Audio only", lambda: self.downloadRequested.emit(self.item, "audio", 0))
        m.exec(self.dl_b.mapToGlobal(QPoint(0, self.dl_b.height())))

    def is_active(self):
        return self.item is not None

    def is_playing(self):
        return self.engine.is_playing()
