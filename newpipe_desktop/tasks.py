"""Run blocking work (yt-dlp, HTTP) on a thread pool; deliver results on the GUI thread."""
from __future__ import annotations

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot


class _Bridge(QObject):
    delivered = Signal(object, object)   # callback, payload

    def __init__(self):
        super().__init__()
        self.delivered.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

    @Slot(object, object)
    def _deliver(self, cb, payload):
        try:
            cb(payload)
        except RuntimeError:
            pass  # target widget already destroyed


_bridge: _Bridge | None = None


def init():
    global _bridge
    _bridge = _Bridge()


class _Job(QRunnable):
    def __init__(self, fn, on_done, on_fail):
        super().__init__()
        self.fn, self.on_done, self.on_fail = fn, on_done, on_fail

    def run(self):
        try:
            try:
                res = self.fn()
            except Exception as e:  # noqa: BLE001
                if self.on_fail:
                    _bridge.delivered.emit(self.on_fail, _clean(e))
                return
            if self.on_done:
                _bridge.delivered.emit(self.on_done, res)
        except RuntimeError:
            pass  # application is shutting down


def _clean(e: Exception) -> str:
    msg = str(e).replace("ERROR: ", "")
    return msg.splitlines()[0][:300] if msg else e.__class__.__name__


def run_async(fn, on_done=None, on_fail=None):
    QThreadPool.globalInstance().start(_Job(fn, on_done, on_fail))
