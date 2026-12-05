"""Import/export subscriptions: NewPipe JSON (compatible with the Android app) and
Google Takeout CSV."""
from __future__ import annotations

import csv
import json

from . import __version__
from .util import channel_id_from_url, channel_url


def export_newpipe(rows) -> str:
    return json.dumps({
        "app_version": __version__, "app_version_int": 1,
        "subscriptions": [{"service_id": 0, "url": r["url"], "name": r["name"] or ""} for r in rows],
    }, indent=2)


def parse_import(text: str) -> list[dict]:
    """Return [{'url','name','channel_id'}] from NewPipe JSON or Takeout CSV."""
    text = text.lstrip("﻿")
    out = []
    if text.lstrip().startswith("{"):
        for s in json.loads(text).get("subscriptions", []):
            if s.get("service_id", 0) != 0:
                continue  # other services (SoundCloud, PeerTube...) are not supported
            url = s.get("url", "")
            out.append({"url": url, "name": s.get("name", ""), "channel_id": channel_id_from_url(url)})
    else:
        for row in csv.DictReader(text.splitlines()):
            cid = (row.get("Channel ID") or row.get("Channel Id") or "").strip()
            if cid:
                out.append({"url": channel_url(cid), "name": (row.get("Channel title") or "").strip(),
                            "channel_id": cid})
    return out
