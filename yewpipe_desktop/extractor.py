"""Data access layer. Wraps yt-dlp (the Python equivalent of NewPipeExtractor),
YouTube's public RSS feeds and the public search-suggestion endpoint.
No Google account, API key or tracking is involved."""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from datetime import datetime, timezone

from .util import channel_id_from_url, channel_url, classify_url

UA = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
# YouTube needs a JavaScript runtime; yt-dlp alone only looks for deno, so name every one it supports
JS_RUNTIMES = {"deno": {}, "node": {}, "quickjs": {}, "bun": {}}


@dataclass
class Item:
    kind: str = "video"          # video | channel | playlist
    url: str = ""
    title: str = ""
    uploader: str = ""
    uploader_url: str = ""
    duration: int = 0
    views: int = 0
    thumbnail: str = ""
    published: str = ""
    count: int = 0               # subscribers (channel) / videos (playlist)


@dataclass
class Format:
    url: str
    height: int = 0
    fps: int = 0
    ext: str = ""
    abr: int = 0
    vcodec: str = "none"
    acodec: str = "none"
    size: int = 0

    @property
    def label(self) -> str:
        if self.height:
            return f"{self.height}p" + (f"{self.fps}" if self.fps > 30 else "")
        return f"{self.abr or '?'} kbps {self.ext}"


@dataclass
class Stream:
    url: str
    title: str = ""
    description: str = ""
    uploader: str = ""
    uploader_url: str = ""
    channel_id: str = ""
    channel_thumb: str = ""
    duration: int = 0
    views: int = 0
    likes: int = 0
    upload_date: str = ""
    thumbnail: str = ""
    is_live: bool = False
    followers: int = 0
    categories: list = field(default_factory=list)
    tags: list = field(default_factory=list)
    headers: dict = field(default_factory=dict)
    video: list = field(default_factory=list)    # video only (needs separate audio: mpv engine)
    muxed: list = field(default_factory=list)    # audio+video, playable in-process
    audio: list = field(default_factory=list)    # audio only
    heights: list = field(default_factory=list)  # every available video height

    def to_item(self) -> Item:
        return Item("video", self.url, self.title, self.uploader, self.uploader_url,
                    self.duration, self.views, self.thumbnail, self.upload_date)


def _best_thumb(e: dict, vid: str = "") -> str:
    if e.get("thumbnail"):
        return e["thumbnail"]
    th = [t for t in (e.get("thumbnails") or []) if t.get("url")]
    if th:
        th.sort(key=lambda t: abs((t.get("width") or 0) - 320))
        return th[0]["url"]
    return f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg" if vid else ""


def _entry_date(e: dict) -> str:
    if e.get("upload_date"):
        return e["upload_date"]
    ts = e.get("timestamp") or e.get("release_timestamp")
    if ts:
        return datetime.fromtimestamp(int(ts), timezone.utc).strftime("%Y%m%d")
    return ""


def entry_to_item(e: dict, default_uploader: str = "") -> Item | None:
    if not e:
        return None
    url = e.get("url") or e.get("webpage_url") or ""
    eid = e.get("id") or ""
    if url and not url.startswith("http"):
        url = f"https://www.youtube.com/watch?v={url}"
    if not url and eid:
        url = f"https://www.youtube.com/watch?v={eid}"
    if not url:
        return None
    if "list=" in url and "watch?v=" not in url or "/playlist" in url:
        kind = "playlist"
    elif any(s in url for s in ("/channel/", "/@", "/user/", "/c/")) and "watch?v=" not in url:
        kind = "channel"
    else:
        kind = "video"
    uploader = e.get("uploader") or e.get("channel") or default_uploader or ""
    if kind == "channel":
        uploader = ""
    return Item(
        kind=kind, url=url,
        title=e.get("title") or e.get("channel") or e.get("uploader") or url,
        uploader=uploader,
        uploader_url=e.get("uploader_url") or e.get("channel_url") or "",
        duration=int(e.get("duration") or 0),
        views=int(e.get("view_count") or 0),
        thumbnail=_best_thumb(e, eid if kind == "video" else ""),
        published=_entry_date(e),
        count=int(e.get("channel_follower_count") or e.get("playlist_count") or 0),
    )


def parse_feed(xml_text: str) -> list[Item]:
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
          "m": "http://search.yahoo.com/mrss/"}
    root = ET.fromstring(xml_text)
    out = []
    for e in root.findall("a:entry", ns):
        vid = e.findtext("yt:videoId", "", ns)
        if not vid:
            continue
        thumb = e.find("m:group/m:thumbnail", ns)
        stats = e.find("m:group/m:community/m:statistics", ns)
        out.append(Item(
            kind="video", url=f"https://www.youtube.com/watch?v={vid}",
            title=e.findtext("a:title", "", ns),
            uploader=e.findtext("a:author/a:name", "", ns),
            uploader_url=e.findtext("a:author/a:uri", "", ns),
            thumbnail=thumb.get("url") if thumb is not None else f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg",
            views=int(stats.get("views", 0)) if stats is not None else 0,
            published=e.findtext("a:published", "", ns),
        ))
    return out


class Backend:
    proxy = ""

    # ---- helpers
    def _ydl(self, **extra):
        import yt_dlp
        opts = {"quiet": True, "no_warnings": True, "skip_download": True, "socket_timeout": 20,
                "extract_flat": "in_playlist", "noplaylist": True, "http_headers": {"User-Agent": UA},
                "js_runtimes": JS_RUNTIMES,
                # without this yt-dlp leaves list entries undated ("2 days ago" -> approximate timestamp)
                "extractor_args": {"youtubetab": {"approximate_date": ["1"]}}}
        if self.proxy:
            opts["proxy"] = self.proxy
        opts.update(extra)
        return yt_dlp.YoutubeDL(opts)

    def _entries(self, url, count, default_uploader=""):
        info = self._ydl(playlistend=count, noplaylist=False).extract_info(url, download=False)
        items = [entry_to_item(e, default_uploader) for e in (info.get("entries") or [])]
        return info, [i for i in items if i]

    def _http(self, url, timeout=15):
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        if self.proxy:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler(
                {"http": self.proxy, "https": self.proxy}))
            return opener.open(req, timeout=timeout).read()
        return urllib.request.urlopen(req, timeout=timeout).read()

    # ---- public API
    def search(self, query: str, kind: str, count: int) -> list[Item]:
        sp = {"video": "EgIQAQ%3D%3D", "channel": "EgIQAg%3D%3D", "playlist": "EgIQAw%3D%3D"}.get(kind, "")
        url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query)
        if sp:
            url += "&sp=" + sp
        return self._entries(url, count)[1]

    def trending(self, count: int) -> list[Item]:
        try:
            items = self._entries("https://www.youtube.com/feed/trending", count)[1]
            if items:
                return items
        except Exception:
            pass  # YouTube removed the trending page for many regions; fall back to search
        return self._entries(f"ytsearch{count}:trending now", count)[1]

    def channel(self, url: str, count: int):
        base = url.rstrip("/")
        for tab in ("/videos", "/streams", "/shorts", "/featured", "/playlists", "/community"):
            if base.endswith(tab):
                base = base[: -len(tab)]
        info, items = self._entries(base + "/videos", count)
        name = info.get("channel") or info.get("uploader") or info.get("title") or ""
        for it in items:
            it.uploader = it.uploader or name
        avatar = ""
        for t in info.get("thumbnails") or []:
            if str(t.get("id", "")).startswith("avatar"):
                avatar = t["url"]
        meta = {"name": name.replace(" - Videos", ""), "channel_id": info.get("channel_id") or channel_id_from_url(url),
                "url": info.get("channel_url") or base, "subscribers": info.get("channel_follower_count") or 0,
                "description": info.get("description") or "", "avatar": avatar}
        if meta["channel_id"]:
            meta["url"] = channel_url(meta["channel_id"])
        return items, meta

    def playlist(self, url: str, count: int):
        info, items = self._entries(url, count)
        meta = {"name": info.get("title") or "Playlist", "uploader": info.get("uploader") or info.get("channel") or ""}
        return items, meta

    def resolve_channel(self, url: str) -> dict:
        """Look up channel id/name/avatar for a @handle or /user/ URL."""
        _, meta = self.channel(url, 1)
        return meta

    def stream(self, url: str) -> Stream:
        info = self._ydl(extract_flat=False).extract_info(url, download=False)
        if info.get("_type") == "playlist" and info.get("entries"):
            info = info["entries"][0]
        s = Stream(url=info.get("webpage_url") or url, title=info.get("title") or "",
                   description=info.get("description") or "",
                   uploader=info.get("uploader") or info.get("channel") or "",
                   uploader_url=info.get("uploader_url") or info.get("channel_url") or "",
                   channel_id=info.get("channel_id") or "",
                   duration=int(info.get("duration") or 0), views=int(info.get("view_count") or 0),
                   likes=int(info.get("like_count") or 0), upload_date=info.get("upload_date") or "",
                   thumbnail=info.get("thumbnail") or "", is_live=bool(info.get("is_live")),
                   followers=int(info.get("channel_follower_count") or 0),
                   categories=list(info.get("categories") or []), tags=list(info.get("tags") or [])[:12],
                   headers=dict(info.get("http_headers") or {}))
        if not s.upload_date and info.get("timestamp"):
            s.upload_date = _entry_date(info)
        heights = set()
        for f in info.get("formats") or []:
            u = f.get("url")
            proto = f.get("protocol") or ""
            if not u or proto.startswith(("mhtml", "rtsp", "rtmp")) or f.get("format_note") == "storyboard":
                continue
            v, a = f.get("vcodec") or "none", f.get("acodec") or "none"
            fmt = Format(u, int(f.get("height") or 0), int(f.get("fps") or 0), f.get("ext") or "",
                         int(f.get("abr") or 0), v, a, int(f.get("filesize") or f.get("filesize_approx") or 0))
            if v != "none":
                heights.add(fmt.height)
            if v != "none" and a != "none":
                s.muxed.append(fmt)
            elif v == "none" and a != "none":
                s.audio.append(fmt)
            elif v != "none" and a == "none":
                s.video.append(fmt)
        s.heights = sorted((h for h in heights if h), reverse=True)

        def vrank(f):  # prefer h264/mp4: best compatibility with Qt's ffmpeg backend
            return (f.height, f.vcodec.startswith("avc1"), f.ext == "mp4")
        best = {}
        for f in s.muxed:
            if f.height not in best or vrank(f) > vrank(best[f.height]):
                best[f.height] = f
        s.muxed = sorted(best.values(), key=lambda f: -f.height)
        s.audio.sort(key=lambda f: (f.ext == "m4a", f.abr), reverse=True)
        return s

    def suggestions(self, query: str) -> list[str]:
        try:
            u = "https://suggestqueries.google.com/complete/search?client=firefox&ds=yt&q=" + urllib.parse.quote(query)
            return list(json.loads(self._http(u, 5).decode("utf-8", "replace"))[1])[:8]
        except Exception:
            return []

    def feed(self, channel_ids: list[str], per_channel: int = 15):
        """Latest uploads of all subscriptions via public RSS (no API, no login)."""
        def one(cid):
            try:
                xml = self._http("https://www.youtube.com/feeds/videos.xml?channel_id=" + cid).decode("utf-8")
                return parse_feed(xml)[:per_channel], None
            except Exception as e:  # noqa: BLE001
                return [], f"{cid}: {e}"
        items, errors = [], []
        with ThreadPoolExecutor(max_workers=8) as ex:
            for got, err in ex.map(one, channel_ids):
                items += got
                if err:
                    errors.append(err)
        items.sort(key=lambda i: i.published, reverse=True)
        return items, errors


backend: Backend = Backend()


def use_mock():
    global backend
    from .mock import MockBackend
    backend = MockBackend()
    return backend
