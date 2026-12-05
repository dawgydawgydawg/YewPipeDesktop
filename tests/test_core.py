import json
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from yewpipe_desktop import importexport
from yewpipe_desktop.db import DB
from yewpipe_desktop.extractor import Item, entry_to_item, parse_feed
from yewpipe_desktop.util import channel_id_from_url, classify_url, fmt_count, fmt_duration

CID = "UC" + "x" * 22

FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/"
 xmlns="http://www.w3.org/2005/Atom">
 <entry><yt:videoId>abc123</yt:videoId><title>Hello</title>
  <author><name>Chan</name><uri>https://www.youtube.com/channel/%s</uri></author>
  <published>2026-01-02T03:04:05+00:00</published>
  <media:group><media:thumbnail url="https://i.ytimg.com/vi/abc123/hq.jpg"/>
   <media:community><media:statistics views="42"/></media:community></media:group></entry>
</feed>""" % CID


def test_format_helpers():
    assert fmt_duration(65) == "1:05" and fmt_duration(3725) == "1:02:05" and fmt_duration(0) == ""
    assert fmt_count(1_250_000, "views") == "1.2M views" or fmt_count(1_250_000, "views") == "1.3M views"
    assert fmt_count(999) == "999" and fmt_count(None) == ""


def test_urls():
    assert classify_url("hello") is None
    assert classify_url("https://www.youtube.com/@foo")[0] == "channel"
    assert classify_url("https://www.youtube.com/playlist?list=PL1")[0] == "playlist"
    assert classify_url("https://youtu.be/abc")[0] == "video"
    assert channel_id_from_url(f"https://www.youtube.com/channel/{CID}") == CID


def test_feed_parse():
    (it,) = parse_feed(FEED)
    assert it.url.endswith("abc123") and it.title == "Hello" and it.views == 42
    assert it.uploader == "Chan" and it.published.startswith("2026-01-02")


def test_entry_to_item():
    v = entry_to_item({"id": "abc", "title": "T", "url": "https://www.youtube.com/watch?v=abc", "duration": 5})
    assert v.kind == "video" and v.thumbnail.endswith("/abc/mqdefault.jpg")
    c = entry_to_item({"title": "C", "url": f"https://www.youtube.com/channel/{CID}"})
    assert c.kind == "channel"
    p = entry_to_item({"title": "P", "url": "https://www.youtube.com/playlist?list=PL1"})
    assert p.kind == "playlist"
    assert entry_to_item({}) is None


def test_db_roundtrip():
    db = DB()
    db.subscribe(f"https://www.youtube.com/channel/{CID}", "Chan", CID)
    assert db.is_subscribed(CID) and not db.is_subscribed("nope")
    db.unsubscribe(CID)
    assert not db.is_subscribed(CID)

    it = Item("video", "https://www.youtube.com/watch?v=1", "One", "U")
    db.add_history(it)
    db.set_position(it.url, 4200)
    assert db.get_position(it.url) == 4200 and db.history()[0].title == "One"
    db.add_history(it)  # re-watch keeps position
    assert db.get_position(it.url) == 4200

    pid = db.create_playlist("Fav")
    assert db.create_playlist("Fav") == pid
    db.add_to_playlist(pid, it)
    db.add_to_playlist(pid, it)
    assert [r["n"] for r in db.playlists()] == [1]
    db.remove_from_playlist(pid, it.url)
    assert db.playlist_items(pid) == []

    db.add_search("linux")
    assert db.recent_searches("li") == ["linux"]


def test_import_export_roundtrip():
    db = DB()
    db.subscribe(f"https://www.youtube.com/channel/{CID}", "Chan", CID)
    data = importexport.export_newpipe(db.subscriptions())
    assert json.loads(data)["subscriptions"][0]["service_id"] == 0
    (row,) = importexport.parse_import(data)
    assert row["channel_id"] == CID and row["name"] == "Chan"
    # a NewPipe export may contain non-YouTube services; they are skipped
    other = json.dumps({"subscriptions": [{"service_id": 1, "url": "https://soundcloud.com/x", "name": "x"}]})
    assert importexport.parse_import(other) == []
    csv_text = f"Channel ID,Channel URL,Channel title\n{CID},http://www.youtube.com/channel/{CID},Chan\n"
    assert importexport.parse_import(csv_text)[0]["channel_id"] == CID


def test_list_entries_get_dates():
    from yewpipe_desktop.extractor import Backend
    opts = Backend()._ydl().params
    assert opts["extractor_args"]["youtubetab"]["approximate_date"]       # makes yt-dlp emit timestamps
    it = entry_to_item({"id": "abc", "title": "T", "url": "https://www.youtube.com/watch?v=abc",
                        "timestamp": 1700000000})
    assert it.published == "20231114"


def _proxy(items):
    from yewpipe_desktop.models import ItemModel, ItemProxy
    m, p = ItemModel(), ItemProxy()
    m.set_items(items)
    p.setSourceModel(m)
    return p


def _titles(p):
    return [p.index(r, 0).data() for r in range(p.rowCount())]


def test_filter_and_sort_results():
    items = [
        Item("video", "u1", "Rust tutorial", "Alice", views=500, duration=600, published="20260110"),
        Item("video", "u2", "Linux kernel deep dive", "Bob", views=9000, duration=3600, published="20260301"),
        Item("video", "u3", "Cooking pasta", "Alice", views=0, duration=0, published=""),   # unknown meta
        Item("video", "u4", "Rust vs Go", "Carol", views=70, duration=60, published="2026-02-05T10:00:00+00:00"),
    ]
    p = _proxy(items)
    assert _titles(p) == ["Rust tutorial", "Linux kernel deep dive", "Cooking pasta", "Rust vs Go"]

    p.set_sort("Newest first")
    assert _titles(p) == ["Linux kernel deep dive", "Rust vs Go", "Rust tutorial", "Cooking pasta"]
    p.set_sort("Oldest first")                       # unknown date stays last in both directions
    assert _titles(p) == ["Rust tutorial", "Rust vs Go", "Linux kernel deep dive", "Cooking pasta"]
    p.set_sort("Most views")
    assert _titles(p)[:3] == ["Linux kernel deep dive", "Rust tutorial", "Rust vs Go"] and _titles(p)[-1] == "Cooking pasta"
    p.set_sort("Shortest")
    assert _titles(p)[0] == "Rust vs Go" and _titles(p)[-1] == "Cooking pasta"
    p.set_sort("Title Z–A")
    assert _titles(p)[0] == "Rust vs Go"
    p.set_sort("Channel A–Z")
    assert _titles(p)[0] in ("Rust tutorial", "Cooking pasta")      # Alice first

    p.set_sort("Default order")
    p.set_filter("rust")                              # title match, case-insensitive
    assert _titles(p) == ["Rust tutorial", "Rust vs Go"]
    p.set_filter("alice rust")                        # every word, across title + channel
    assert _titles(p) == ["Rust tutorial"]
    p.set_filter("zzz")
    assert _titles(p) == []
    p.set_filter("")
    assert p.rowCount() == 4


def test_migrate_legacy(tmp_path, monkeypatch):
    from yewpipe_desktop import settings
    data, conf = tmp_path / "data", tmp_path / "config"
    (data / "newpipe-desktop").mkdir(parents=True)
    (data / "newpipe-desktop" / "newpipe.db").write_text("db")
    (conf / "newpipe-desktop").mkdir(parents=True)
    (conf / "newpipe-desktop" / "newpipe-desktop.conf").write_text("[General]")
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(conf))
    settings.migrate_legacy()
    assert (data / "yewpipe-desktop" / "yewpipe.db").read_text() == "db"
    assert (conf / "yewpipe-desktop" / "yewpipe-desktop.conf").exists()
    assert not (data / "newpipe-desktop").exists()
    settings.migrate_legacy()           # second run changes nothing
    assert (data / "yewpipe-desktop" / "yewpipe.db").read_text() == "db"
