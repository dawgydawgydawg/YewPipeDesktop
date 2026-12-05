"""Playback engines. `MpvEngine` (libmpv rendered into a Qt OpenGL widget) plays any codec and
separate video+audio streams, i.e. every YouTube quality. `QtEngine` (QtMultimedia) is the
fallback when libmpv is not installed; it can only play combined audio+video streams."""
from __future__ import annotations

import locale
import os

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QImage, QOpenGLContext, QPainter
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QWidget


def mpv_available() -> bool:
    try:
        import mpv  # noqa: F401  (raises OSError when libmpv is missing)
        return True
    except Exception:  # noqa: BLE001
        return False


class Engine(QObject):
    positionChanged = Signal(int)
    durationChanged = Signal(int)
    playingChanged = Signal(bool)
    ended = Signal()
    loaded = Signal()
    error = Signal(str)
    name = ""
    can_play_split_streams = False
    supports_popup = False

    def widget(self): ...
    def load(self, video_url, audio_url=None, start_ms=0, headers=None): ...
    def toggle(self): ...
    def pause(self): ...
    def stop(self): ...
    def seek(self, ms): ...
    def position(self) -> int: ...
    def duration(self) -> int: ...
    def has_media(self) -> bool: ...
    def is_playing(self) -> bool: ...
    def set_volume(self, v: float): ...
    def toggle_mute(self): ...
    def set_rate(self, r: float): ...
    def shutdown(self): ...


# ---------------------------------------------------------------------------- Qt
class _VideoWidget(QVideoWidget):
    doubleClicked = Signal()
    clicked = Signal()

    def mouseDoubleClickEvent(self, e):
        self.doubleClicked.emit()

    def mousePressEvent(self, e):
        self.clicked.emit()


class QtEngine(Engine):
    name = "qt"
    supports_popup = True

    def __init__(self):
        super().__init__()
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.audio.setVolume(0.8)
        self.video = _VideoWidget()
        self.video.setMinimumHeight(200)
        self.player.setVideoOutput(self.video)
        self._start = 0
        self.player.positionChanged.connect(self._pos)
        self.player.durationChanged.connect(self._dur)
        self.player.playbackStateChanged.connect(self._state)
        self.player.mediaStatusChanged.connect(self._status)
        self.player.errorOccurred.connect(self._err)

    def widget(self):
        return self.video

    def attach_video(self, w):
        self.player.setVideoOutput(w or self.video)

    def _pos(self, v):      # Qt emits qlonglong; our signals are plain int
        self.positionChanged.emit(int(v))

    def _dur(self, v):
        self.durationChanged.emit(int(v))

    def _state(self, st):
        self.playingChanged.emit(st == QMediaPlayer.PlaybackState.PlayingState)

    def _status(self, st):
        S = QMediaPlayer.MediaStatus
        if st in (S.LoadedMedia, S.BufferedMedia):
            if self._start:
                pos, self._start = self._start, 0
                self.player.setPosition(pos)
            self.loaded.emit()
        elif st == S.EndOfMedia:
            self.ended.emit()

    def _err(self, err, msg):
        if err != QMediaPlayer.Error.NoError:
            self.error.emit(msg)

    def load(self, video_url, audio_url=None, start_ms=0, headers=None):
        self._start = start_ms
        self.player.setSource(QUrl(video_url or audio_url))
        self.player.play()

    def toggle(self):
        if self.is_playing():
            self.player.pause()
        elif self.has_media():
            self.player.play()

    def pause(self):
        self.player.pause()

    def stop(self):
        self.player.stop()
        self.player.setSource(QUrl())

    def seek(self, ms):
        self.player.setPosition(max(0, int(ms)))

    def position(self):
        return self.player.position()

    def duration(self):
        return self.player.duration()

    def has_media(self):
        return self.player.source().isValid()

    def is_playing(self):
        return self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def set_volume(self, v):
        self.audio.setVolume(v)

    def toggle_mute(self):
        self.audio.setMuted(not self.audio.isMuted())

    def set_rate(self, r):
        self.player.setPlaybackRate(r)

    def shutdown(self):
        self.player.stop()


# ---------------------------------------------------------------------------- mpv
class MpvGLWidget(QOpenGLWidget):
    doubleClicked = Signal()
    clicked = Signal()
    ready = Signal()          # render context created: safe to start playback
    _redraw = Signal()

    def __init__(self, engine):
        super().__init__()
        self.engine, self.ctx = engine, None
        self._last_size = None
        self.setMinimumHeight(200)
        self._redraw.connect(self.update, Qt.ConnectionType.QueuedConnection)

    def initializeGL(self):
        from mpv import MpvGlGetProcAddressFn, MpvRenderContext

        def get_proc(_, name):
            gl = QOpenGLContext.currentContext()
            return int(gl.getProcAddress(name)) if gl else 0

        if self.ctx:
            self.ctx.free()
        self._get_proc = MpvGlGetProcAddressFn(get_proc)   # keep a reference
        self.ctx = MpvRenderContext(self.engine.mpv, "opengl",
                                    opengl_init_params={"get_proc_address": self._get_proc})
        self.ctx.update_cb = self._redraw.emit
        self.ready.emit()

    def paintGL(self):
        if not self.ctx:
            return
        new_frame = self.ctx.update()   # libmpv: must be polled to consume the update flags
        size = (self.width(), self.height(), self.devicePixelRatioF())
        if new_frame or size != self._last_size:
            self._last_size = size
            r = size[2]
            self.ctx.render(flip_y=True, block_for_target_time=False, opengl_fbo={
                "w": int(size[0] * r), "h": int(size[1] * r), "fbo": self.defaultFramebufferObject()})
            self.ctx.report_swap()

    def free(self):
        if self.ctx:
            self.makeCurrent()
            self.ctx.free()
            self.ctx = None
            self.doneCurrent()

    def mouseDoubleClickEvent(self, e):
        self.doubleClicked.emit()

    def mousePressEvent(self, e):
        self.clicked.emit()


class MpvSwWidget(QWidget):
    """libmpv software renderer: mpv renders into a memory buffer, Qt paints it. Needs no OpenGL
    (slower than the GL widget, fine up to 1080p on a modern CPU); used when GL is unavailable."""
    doubleClicked = Signal()
    clicked = Signal()
    ready = Signal()
    _redraw = Signal()

    def __init__(self, engine):
        super().__init__()
        from ctypes import c_size_t, c_void_p, c_int
        from mpv import MpvRenderContext, MpvRenderParam
        # python-mpv does not know the software-render parameters yet (libmpv/render.h)
        MpvRenderParam.TYPES.update({"sw_size": (17, c_void_p), "sw_format": (18, str),
                                     "sw_stride": (19, c_void_p), "sw_pointer": (20, c_void_p)})
        self.engine = engine
        self.setMinimumHeight(200)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.ctx = MpvRenderContext(engine.mpv, "sw")
        self._redraw.connect(self.update, Qt.ConnectionType.QueuedConnection)
        self.ctx.update_cb = self._redraw.emit

    def paintEvent(self, _e):
        from ctypes import c_int, c_size_t, c_ubyte, pointer
        p = QPainter(self)
        w, h = max(self.width(), 2), max(self.height(), 2)
        if not self.ctx:
            p.fillRect(self.rect(), Qt.GlobalColor.black)
            return
        self.ctx.update()
        stride = w * 4
        buf = (c_ubyte * (stride * h))()
        self.ctx.render(sw_size=(c_int * 2)(w, h), sw_format="rgb0", sw_stride=pointer(c_size_t(stride)),
                        sw_pointer=buf)
        img = QImage(bytes(buf), w, h, stride, QImage.Format.Format_RGBX8888)
        p.drawImage(0, 0, img)

    def free(self):
        if self.ctx:
            self.ctx.free()
            self.ctx = None

    def mouseDoubleClickEvent(self, e):
        self.doubleClicked.emit()

    def mousePressEvent(self, e):
        self.clicked.emit()


class MpvEngine(Engine):
    name = "mpv"
    can_play_split_streams = True

    def __init__(self, proxy: str = "", render: str = "gl"):
        super().__init__()
        self.render = render            # "gl" (OpenGL widget) | "sw" (software renderer)
        import mpv
        locale.setlocale(locale.LC_NUMERIC, "C")   # libmpv requirement
        extra = {}
        if os.environ.get("YEWPIPE_MPV_LOG"):   # debugging aid
            extra = {"log_handler": lambda lvl, pfx, msg: print(f"[mpv:{pfx}] {msg}", end=""), "loglevel": "v"}
        opts = dict(vo="libmpv", **extra, hwdec="auto-safe", keep_open="yes", idle="yes",
                    input_default_bindings=False, input_vo_keyboard=False,
                    terminal="no", cache="yes", demuxer_max_bytes="150MiB")
        try:
            m = mpv.MPV(**opts, osc="no", ytdl="no")
        except AttributeError:      # a libmpv built without script support has neither option, nor needs them
            m = mpv.MPV(**opts)
        self.mpv = m
        if proxy.startswith("http"):
            m["http-proxy"] = proxy
        self.gl = MpvGLWidget(self) if render == "gl" else MpvSwWidget(self)
        self.gl.ready.connect(self._gl_ready)
        self._pending = None
        self._pos = self._dur = 0
        self._audio_url = None
        self._flags = {"pause": False, "idle": True, "eof": False}
        m.observe_property("time-pos", self._on_pos)
        m.observe_property("duration", self._on_dur)
        m.observe_property("pause", lambda n, v: self._flag("pause", bool(v)))
        m.observe_property("idle-active", lambda n, v: self._flag("idle", bool(v)))
        m.observe_property("eof-reached", lambda n, v: self._flag("eof", bool(v)))

        @m.event_callback("file-loaded")
        def _loaded(_ev):
            if self._audio_url:
                try:
                    m.command("audio-add", self._audio_url, "select")
                except Exception as e:  # noqa: BLE001
                    self.error.emit(f"Could not attach audio stream: {e}")
            self.loaded.emit()

        @m.event_callback("end-file")
        def _end(ev):
            try:
                d = ev.as_dict() if hasattr(ev, "as_dict") else {}
                reason = d.get("reason", b"")
                reason = reason.decode() if isinstance(reason, bytes) else str(reason)
                if reason == "error":
                    self.error.emit(str(d.get("file_error") or "mpv could not play this stream"))
            except Exception:  # noqa: BLE001
                pass

    # mpv callbacks run on mpv's thread; signals are queued to the GUI thread
    def _on_pos(self, _n, v):
        if v is not None:
            self._pos = int(v * 1000)
            self.positionChanged.emit(self._pos)

    def _on_dur(self, _n, v):
        self._dur = int((v or 0) * 1000)
        self.durationChanged.emit(self._dur)

    def _flag(self, k, v):
        was = self.is_playing()
        self._flags[k] = v
        now = self.is_playing()
        if k == "eof" and v:
            self.ended.emit()
        if was != now:
            self.playingChanged.emit(now)

    def widget(self):
        return self.gl

    def load(self, video_url, audio_url=None, start_ms=0, headers=None):
        if self.gl.ctx is None:
            # The OpenGL widget only creates its render context once it is shown. Starting playback
            # earlier makes mpv drop the video track, so wait for it (or give up if GL is unavailable).
            self._pending = (video_url, audio_url, start_ms, headers)
            QTimer.singleShot(3000, self._gl_timeout)
            return
        self._pending = None
        self._load(video_url, audio_url, start_ms, headers)

    def _gl_ready(self):
        # Called from inside initializeGL (mid first paint): start playback from the event loop instead.
        QTimer.singleShot(0, self._start_pending)

    def _start_pending(self):
        if self._pending:
            args, self._pending = self._pending, None
            self._load(*args)

    def _gl_timeout(self):
        if self._pending and self.gl.ctx is None:
            self._pending = None
            self.error.emit("OpenGL context unavailable")

    def _load(self, video_url, audio_url, start_ms, headers):
        m = self.mpv
        headers = dict(headers or {})
        ua = headers.pop("User-Agent", None) or headers.pop("user-agent", None)
        if ua:
            m["user-agent"] = ua
        m["http-header-fields"] = [f"{k}: {v}" for k, v in headers.items()]
        m["start"] = f"{start_ms / 1000:.2f}" if start_ms else "none"
        m["pause"] = False
        self._flags["eof"] = False
        self._audio_url = audio_url if video_url else None
        m.loadfile(video_url or audio_url)

    def toggle(self):
        if self.has_media():
            if self._flags["eof"]:
                self.mpv.command("seek", 0, "absolute")
            self.mpv.pause = not self.mpv.pause

    def pause(self):
        self.mpv.pause = True

    def stop(self):
        self._audio_url = None
        self._pending = None
        self.mpv.command("stop")
        self._pos = self._dur = 0

    def seek(self, ms):
        if self.has_media():
            self.mpv.command("seek", max(0, ms) / 1000, "absolute")

    def position(self):
        return self._pos

    def duration(self):
        return self._dur

    def has_media(self):
        return not self._flags["idle"]

    def is_playing(self):
        f = self._flags
        return not f["pause"] and not f["idle"] and not f["eof"]

    def set_volume(self, v):
        self.mpv.volume = v * 100

    def toggle_mute(self):
        self.mpv.mute = not self.mpv.mute

    def set_rate(self, r):
        self.mpv.speed = r

    def shutdown(self):
        try:
            self.gl.free()
            self.mpv.terminate()
        except Exception:  # noqa: BLE001
            pass


def make_engine(preference: str, proxy: str = "") -> Engine:
    """preference: auto | mpv (OpenGL) | mpv-sw (software rendering) | qt"""
    if preference != "qt" and mpv_available():
        for render in (("sw",) if preference == "mpv-sw" else ("gl",)):
            try:
                return MpvEngine(proxy, render)
            except Exception:  # noqa: BLE001
                pass
    return QtEngine()
