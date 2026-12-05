from __future__ import annotations

from PySide6.QtCore import (QAbstractListModel, QModelIndex, QObject, QRect, QRectF, QSize, QSortFilterProxyModel, Qt,
                            QUrl, Signal)
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPalette, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkDiskCache, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

from .extractor import Item
from .settings import cache_dir
from .util import fmt_count, fmt_date, fmt_duration


class Thumbs(QObject):
    """Async thumbnail cache (memory + disk)."""
    loaded = Signal()

    def __init__(self):
        super().__init__()
        self.nam = QNetworkAccessManager(self)
        disk = QNetworkDiskCache(self)
        disk.setCacheDirectory(cache_dir() + "/thumbs")
        disk.setMaximumCacheSize(200 * 1024 * 1024)
        self.nam.setCache(disk)
        self.mem: dict[str, QPixmap] = {}
        self.pending: set[str] = set()

    def _mock(self, key: str) -> QPixmap:
        h = abs(hash(key)) % 360
        pm = QPixmap(320, 180)
        pm.fill(QColor.fromHsv(h, 120, 170))
        return pm

    def get(self, url: str) -> QPixmap | None:
        if not url:
            return None
        pm = self.mem.get(url)
        if pm is not None:
            return pm
        if url.startswith("mock:"):
            pm = self.mem[url] = self._mock(url)
            return pm
        if url not in self.pending and url.startswith("http"):
            self.pending.add(url)
            req = QNetworkRequest(QUrl(url))
            req.setAttribute(QNetworkRequest.Attribute.CacheLoadControlAttribute,
                             QNetworkRequest.CacheLoadControl.PreferCache)
            req.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
            rep = self.nam.get(req)
            rep.finished.connect(lambda r=rep, u=url: self._done(r, u))
        return None

    def _done(self, rep: QNetworkReply, url: str):
        self.pending.discard(url)
        pm = QPixmap()
        if rep.error() == QNetworkReply.NetworkError.NoError and pm.loadFromData(rep.readAll()):
            if len(self.mem) > 600:
                self.mem.pop(next(iter(self.mem)))
            self.mem[url] = pm
            self.loaded.emit()
        rep.deleteLater()


class ItemModel(QAbstractListModel):
    def __init__(self):
        super().__init__()
        self.items: list[Item] = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        it = self.items[index.row()]
        if role == Qt.ItemDataRole.UserRole:
            return it
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return it.title
        return None

    def set_items(self, items):
        self.beginResetModel()
        self.items = list(items)
        self.endResetModel()

    def append(self, items):
        if not items:
            return
        self.beginInsertRows(QModelIndex(), len(self.items), len(self.items) + len(items) - 1)
        self.items += list(items)
        self.endInsertRows()

    def remove(self, row):
        self.beginRemoveRows(QModelIndex(), row, row)
        del self.items[row]
        self.endRemoveRows()


def _date_key(it: Item):
    d = (it.published or "").replace("-", "")[:8]
    return int(d) if d.isdigit() and len(d) == 8 else None


# label -> (key function returning None when the value is unknown, reverse)
SORTS = {
    "Default order": None,
    "Newest first": (_date_key, True),
    "Oldest first": (_date_key, False),
    "Most views": (lambda i: i.views or None, True),
    "Fewest views": (lambda i: i.views or None, False),
    "Longest": (lambda i: i.duration or None, True),
    "Shortest": (lambda i: i.duration or None, False),
    "Title A–Z": (lambda i: i.title.casefold(), False),
    "Title Z–A": (lambda i: i.title.casefold(), True),
    "Channel A–Z": (lambda i: i.uploader.casefold() or None, False),
}


class ItemProxy(QSortFilterProxyModel):
    """Filters (every word must appear in title/channel) and sorts by metadata. Items whose value is
    unknown always sink to the bottom, whichever direction is chosen."""

    def __init__(self):
        super().__init__()
        self._words: list[str] = []
        self._sort = None
        self.setDynamicSortFilter(True)

    def set_filter(self, text: str):
        self._words = text.casefold().split()
        self.invalidate()

    def set_sort(self, label: str):
        self._sort = SORTS.get(label)
        if self._sort is None:
            self.sort(-1)               # back to source order
        else:
            self.sort(0, Qt.SortOrder.AscendingOrder)
            self.invalidate()

    def filterAcceptsRow(self, row, parent):
        if not self._words:
            return True
        it = self.sourceModel().items[row]
        hay = f"{it.title} {it.uploader}".casefold()
        return all(w in hay for w in self._words)

    def lessThan(self, left, right):
        if not self._sort:
            return left.row() < right.row()
        key, reverse = self._sort
        items = self.sourceModel().items
        ka, kb = key(items[left.row()]), key(items[right.row()])
        if ka is None or kb is None:
            return ka is not None and kb is None
        return kb < ka if reverse else ka < kb


ROW_H = 104
THUMB_W, THUMB_H = 160, 90


class ItemDelegate(QStyledItemDelegate):
    def __init__(self, thumbs: Thumbs, parent=None):
        super().__init__(parent)
        self.thumbs = thumbs

    def sizeHint(self, option, index):
        return QSize(400, ROW_H)

    def paint(self, p: QPainter, opt, index):
        it: Item = index.data(Qt.ItemDataRole.UserRole)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = opt.rect
        sel = bool(opt.state & QStyle.StateFlag.State_Selected)
        if sel:
            p.fillRect(r, opt.palette.highlight())
        elif opt.state & QStyle.StateFlag.State_MouseOver:
            c = opt.palette.color(QPalette.ColorRole.Text)
            c.setAlpha(18)
            p.fillRect(r, c)
        fg = opt.palette.color(QPalette.ColorRole.HighlightedText if sel else QPalette.ColorRole.Text)

        circle = it.kind == "channel"
        tw, th = (THUMB_H, THUMB_H) if circle else (THUMB_W, THUMB_H)
        tr = QRect(r.left() + 10, r.top() + (r.height() - th) // 2, tw, th)
        pm = self.thumbs.get(it.thumbnail)
        path = QPainterPath()
        if circle:
            path.addEllipse(QRectF(tr))
        else:
            path.addRoundedRect(QRectF(tr), 6, 6)
        p.setClipPath(path)
        if pm and not pm.isNull():
            scaled = pm.scaled(tr.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                               Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap(tr.topLeft(), scaled, QRect((scaled.width() - tw) // 2, (scaled.height() - th) // 2, tw, th))
        else:
            p.fillRect(tr, QColor(128, 128, 128, 60))
        p.setClipping(False)

        badge = ""
        if it.kind == "video":
            badge = fmt_duration(it.duration)
        elif it.kind == "playlist" and it.count:
            badge = f"{it.count} ▤"
        if badge:
            f = QFont(opt.font)
            f.setPointSizeF(max(f.pointSizeF() - 1.5, 7))
            f.setBold(True)
            p.setFont(f)
            w = p.fontMetrics().horizontalAdvance(badge) + 10
            br = QRect(tr.right() - w - 4, tr.bottom() - 20, w, 17)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(0, 0, 0, 200)))
            p.drawRoundedRect(br, 3, 3)
            p.setPen(QColor("white"))
            p.drawText(br, Qt.AlignmentFlag.AlignCenter, badge)

        x = tr.right() + 14
        tx = QRect(x, r.top() + 10, r.right() - x - 10, r.height() - 20)
        p.setPen(fg)
        tf = QFont(opt.font)
        tf.setBold(True)
        tf.setPointSizeF(tf.pointSizeF() + 0.5)
        p.setFont(tf)
        fm = p.fontMetrics()
        title_rect = QRect(tx.left(), tx.top(), tx.width(), fm.height() * 2)
        p.setClipRect(title_rect)
        p.drawText(title_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap),
                   it.title)
        p.setClipping(False)

        if it.kind == "video":
            parts = [it.uploader, fmt_count(it.views, "views"), fmt_date(it.published)]
        elif it.kind == "channel":
            parts = [fmt_count(it.count, "subscribers"), "Channel"]
        else:
            parts = [it.uploader, "Playlist"]
        meta = " · ".join(x for x in parts if x)
        mf = QFont(opt.font)
        mf.setPointSizeF(max(mf.pointSizeF() - 1, 8))
        p.setFont(mf)
        c = QColor(fg)
        c.setAlpha(170)
        p.setPen(c)
        mr = QRect(tx.left(), title_rect.bottom() + 4, tx.width(), p.fontMetrics().height() + 2)
        p.drawText(mr, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   p.fontMetrics().elidedText(meta, Qt.TextElideMode.ElideRight, mr.width()))
        p.restore()
