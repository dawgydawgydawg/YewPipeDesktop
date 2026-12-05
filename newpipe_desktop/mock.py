"""Offline demo backend (`--mock`): lets the UI be explored/tested without network."""
from __future__ import annotations

import os
import random
import subprocess

from .extractor import Backend, Format, Item, Stream
from .settings import cache_dir

TITLES = ["Lo-fi beats to study to", "How a CPU actually works", "Linux kernel internals - part {n}",
          "Building a desktop app in Qt", "Relaxing rain sounds", "The history of open source",
          "Rust vs C++ in 2026", "Mountain biking in the Alps", "Sourdough from scratch",
          "A tour of the Fediverse", "Retro computing: the 6502", "Why privacy matters"]
CHANNELS = [("Open Source Weekly", "UC" + "a" * 22), ("Tech Tinkerer", "UC" + "b" * 22),
            ("Calm Sounds", "UC" + "c" * 22)]


def _videos(n, seed=0, channel=None):
    rnd = random.Random(seed)
    out = []
    for i in range(n):
        name, cid = channel or rnd.choice(CHANNELS)
        out.append(Item("video", f"https://www.youtube.com/watch?v=mock{seed}x{i:04d}",
                        rnd.choice(TITLES).format(n=i), name, f"https://www.youtube.com/channel/{cid}",
                        rnd.randint(60, 7500), rnd.randint(500, 9_000_000), f"mock:{seed}-{i}",
                        f"2026{rnd.randint(1, 11):02d}{rnd.randint(1, 28):02d}"))
    return out


class MockBackend(Backend):
    def search(self, query, kind, count):
        if kind == "channel" or (kind == "all" and count):
            ch = [Item("channel", f"https://www.youtube.com/channel/{c}", n, count=12345, thumbnail="mock:" + n)
                  for n, c in CHANNELS if query.lower() in n.lower() or kind == "all"]
        else:
            ch = []
        pl = [Item("playlist", "https://www.youtube.com/playlist?list=PLmock", f"{query} - best of",
                   "Open Source Weekly", count=24, thumbnail="mock:pl")] if kind in ("all", "playlist") else []
        vids = _videos(count, seed=len(query)) if kind != "channel" else []
        return (ch[:1] + pl + vids)[:count]

    def trending(self, count):
        return _videos(count, seed=1)

    def channel(self, url, count):
        name, cid = next(((n, c) for n, c in CHANNELS if c in url), CHANNELS[0])
        return _videos(count, 7, (name, cid)), {
            "name": name, "channel_id": cid, "url": f"https://www.youtube.com/channel/{cid}",
            "subscribers": 123_000, "description": "A demo channel.\nSecond line.", "avatar": "mock:" + name}

    def playlist(self, url, count):
        return _videos(min(count, 24), 3), {"name": "Demo playlist", "uploader": "Open Source Weekly"}

    def resolve_channel(self, url):
        return self.channel(url, 1)[1]

    def _media(self):
        """Generate a muxed clip plus separate video-only and audio-only files, like YouTube serves."""
        d = cache_dir()
        paths = {"mux": os.path.join(d, "mock.mp4"), "v": os.path.join(d, "mock_video.mp4"),
                 "a": os.path.join(d, "mock_audio.m4a")}
        src = ["-f", "lavfi", "-i", "testsrc=duration=30:size=640x360:rate=24",
               "-f", "lavfi", "-i", "sine=frequency=440:duration=30"]
        jobs = {"mux": ["-shortest", "-pix_fmt", "yuv420p"], "v": ["-map", "0:v", "-pix_fmt", "yuv420p"],
                "a": ["-map", "1:a"]}
        for k, args in jobs.items():
            if not os.path.exists(paths[k]):
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error"] + src + args + [paths[k]], check=False)
        return {k: "file://" + v for k, v in paths.items()}

    def stream(self, url):
        u = self._media()
        name, cid = CHANNELS[0]
        return Stream(url=url, title="Demo video: " + url[-8:], description=
                      "This is the offline demo. Links like https://example.org work.\n\nLine two.",
                      uploader=name, uploader_url=f"https://www.youtube.com/channel/{cid}", channel_id=cid,
                      duration=30, views=4242, likes=99, upload_date="20260101", thumbnail="mock:stream",
                      muxed=[Format(u["mux"], 360, 24, "mp4", 0, "avc1", "aac")],
                      audio=[Format(u["a"], 0, 0, "m4a", 128, "none", "aac")],
                      video=[Format(u["v"], 720, 24, "mp4", 0, "vp9", "none"),
                             Format(u["v"], 360, 24, "mp4", 0, "avc1", "none")],
                      headers={}, followers=123000, categories=["Education"], tags=["demo", "linux"],
                      heights=[1080, 720, 360, 240])

    def suggestions(self, q):
        return [q + " tutorial", q + " 2026", q + " live"]

    def feed(self, ids, per_channel=15):
        out = []
        for i, c in enumerate(ids):
            out += _videos(per_channel, 20 + i)
        out.sort(key=lambda i: i.published, reverse=True)
        return out, []
