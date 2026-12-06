"""Headless UI walk-through with the mock backend; saves screenshots.
  QT_QPA_PLATFORM=offscreen python tests/smoke.py OUTDIR [light|dark]        (no OpenGL -> Qt engine)
  SMOKE_QPA=xcb xvfb-run -a python tests/smoke.py OUTDIR dark              (OpenGL -> libmpv engine)"""
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", os.environ.get("SMOKE_QPA", "offscreen"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtCore import QPoint
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtWidgets import QApplication

from yewpipe_desktop import extractor, tasks
from yewpipe_desktop.app import MainWindow, apply_theme
from yewpipe_desktop.db import DB
from yewpipe_desktop.settings import Settings

out = sys.argv[1] if len(sys.argv) > 1 else "/tmp"
os.makedirs(out, exist_ok=True)
fmt = QSurfaceFormat()
fmt.setVersion(3, 3)
fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
QSurfaceFormat.setDefaultFormat(fmt)
app = QApplication([])
tasks.init()
extractor.use_mock()
s = Settings("yewpipe-test")
s.set("engine", os.environ.get("SMOKE_ENGINE", "auto"))
s.set("theme", sys.argv[2] if len(sys.argv) > 2 else "dark")
db = DB()
apply_theme(app, s.get("theme"))
w = MainWindow(s, db, app)
w.show()


def wait(cond, timeout=15, what=""):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        try:
            if cond():
                return
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.02)
    raise SystemExit(f"TIMEOUT waiting for {what}")


def settle(sec=0.4):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def snap(name):
    settle()
    w.grab().save(f"{out}/{name}.png")


def loaded(page):
    return lambda: len(page.model.items) > 0


assert w.nav.item(0).data(0x100) == "nowplaying", "Now Playing must be the first tab"
w.go_nav("nowplaying")
assert w.stack.currentWidget() is w.player and w.nav.currentRow() == 0
assert "Nothing playing" in w.player.title.text()
snap("nowplaying_empty")
w.go_nav("trending")
wait(loaded(w.browse), what="trending")
snap("trending")
w.search.setText("linux")
w.do_search()
settle(0.2)
wait(loaded(w.browse), what="search")
# --- filter + sort inside the results
n = w.browse.model.rowCount()
assert w.browse.filter_bar.isVisible(), "filter bar should show for multi-item results"
w.browse.sort_box.setCurrentText("Most views")
settle(0.2)
views = [i.views for i in w.browse.visible_items() if i.views]
assert views == sorted(views, reverse=True), "sort by views failed"
w.browse.filter.setText("cpu")
settle(0.2)
shown = w.browse.visible_items()
assert shown and all("cpu" in (i.title + i.uploader).lower() for i in shown) and len(shown) < n
print("filter+sort OK:", len(shown), "of", n, "match 'cpu'")
snap("search_filtered")
w.browse.filter.clear()
w.browse.sort_box.setCurrentIndex(0)
snap("search")
w.show_channel("https://www.youtube.com/channel/UC" + "a" * 22)
wait(lambda: w._channel_meta is not None, what="channel")
w._header_toggle()
assert db.is_subscribed("UC" + "a" * 22), "subscribe failed"
snap("channel")
w.go_nav("feed")
wait(loaded(w.feed), what="feed")
snap("feed")
w.go_nav("subs")
wait(loaded(w.subs), what="subs")
snap("subs")

w.go_nav("feed")
wait(loaded(w.feed), what="feed again")
assert w.stack.currentWidget() is w.feed
w.player.play(w.feed.model.items[0], w.feed.model.items)
w.show_player()
assert w.stack.currentWidget() is w.player and w.nav.currentRow() == 0, "playing should open Now Playing"
wait(lambda: w.player.stream is not None and w.player.engine.position() > 1000, what="playback")
eng = w.player.engine
print("engine", eng.name, getattr(eng, "render", ""), "| playing", eng.is_playing(), "| pos", eng.position(), "| dur", eng.duration())
print("qualities", [w.player.quality.itemText(i) for i in range(w.player.quality.count())])
print("meta:", w.player.meta.text())
print("notice:", w.player.notice.text() or "-")
v = w.player.video


def colours():
    img = (v.grabFramebuffer() if hasattr(v, "grabFramebuffer") else v.grab().toImage())
    return len({img.pixelColor(x, y).name() for x in range(0, img.width(), 16) for y in range(0, img.height(), 16)})


if eng.name == "qt":
    print("(Qt engine: QVideoWidget cannot be grabbed; pixel check skipped)")
elif eng.render == "gl":
    print("(OpenGL renderer: pixel check skipped; software-GL sandboxes render it unreliably)")
else:
    wait(lambda: colours() > 10, what="video frame rendered")
    print("VIDEO FRAME colours:", colours())
assert "Now Playing" in w.nav.item(0).text() and w.nav.item(0).toolTip().startswith("Demo video")
snap("player")
w.back()
assert w.stack.currentWidget() is w.feed, "back from Now Playing returns to where you were"
wait(loaded(w.feed), what="feed after back")
w.go_nav("nowplaying")
assert w.stack.currentWidget() is w.player and w.player.item is not None
w.player.stop()
assert "Nothing playing" in w.player.title.text()
w.player.play(w.feed.model.items[0], w.feed.model.items)
wait(lambda: w.player.stream is not None and w.player.engine.position() > 500, what="replay")
p = w.player
p.set_fullscreen(True)
wait(lambda: w.isFullScreen() and p.video.width() == w.width(), what="fullscreen")
assert not w.nav.isVisible()
top_left = p.video.mapTo(w, QPoint(0, 0))
video_rect = (top_left.x(), top_left.y(), p.video.width(), p.video.height())
if eng.name != "qt":
    # nothing but the video on screen: it covers the whole window
    assert video_rect == (0, 0, w.width(), w.height()), f"video {video_rect} vs window {w.size()}"
    assert p.osd.isVisible(), "controls show briefly on entering fullscreen"
    assert p.osd.geometry().bottom() == p.height() - 1 and p.osd.width() == p.width()
    snap("fullscreen_controls")
    p._osd_hide()                                   # as after OSD_HIDE_MS without moving the mouse
    assert not p.osd.isVisible() and QApplication.overrideCursor() is not None, "controls and cursor hide"
    snap("fullscreen")
    p._last_cursor = QPoint(-1, -1)                 # the mouse moves
    p._osd_poll()
    assert p.osd.isVisible() and QApplication.overrideCursor() is None, "moving the mouse brings them back"
    p._osd_hide()
    p.seek(10000)
    p._osd_poke()                                   # what a keyboard shortcut does after its action
    assert p.osd.isVisible(), "keyboard use brings them back too"
    print("fullscreen overlay OK: video", p.video.size().toTuple(), "controls", p.osd.geometry().getRect())
else:
    # Qt Multimedia's native video window cannot be drawn over: the controls stay below the video
    assert video_rect[:3] == (0, 0, w.width()) and video_rect[3] + p.controls.height() <= w.height(), \
        f"video {video_rect} vs window {w.size()}"
    assert p.controls.isVisible() and not p.osd.isVisible()
    snap("fullscreen")
p.set_fullscreen(False)
assert w.nav.isVisible()
assert p.controls.parent() is not p.osd and p.controls.isVisible() and not p.osd.isVisible()
assert QApplication.overrideCursor() is None, "cursor is back after leaving fullscreen"
w.go_nav("history")
wait(loaded(w.hist), what="history")
snap("history")
for page in ("downloads", "settings"):
    w.go_nav(page)
    snap(page)
w.close()
print("OK")
