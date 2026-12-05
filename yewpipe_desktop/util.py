from __future__ import annotations

import re
from datetime import datetime, timezone


def fmt_duration(sec) -> str:
    try:
        sec = int(sec or 0)
    except (TypeError, ValueError):
        return ""
    if sec <= 0:
        return ""
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_ms(ms: int) -> str:
    return fmt_duration(max(ms, 0) // 1000) or "0:00"


def fmt_count(n, noun: str = "") -> str:
    try:
        n = int(n or 0)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    for limit, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if n >= limit:
            v = n / limit
            s = f"{v:.1f}".rstrip("0").rstrip(".") if v < 100 else f"{v:.0f}"
            return f"{s}{suffix}" + (f" {noun}" if noun else "")
    return f"{n}" + (f" {noun}" if noun else "")


def fmt_date(value: str) -> str:
    """Accepts YYYYMMDD, ISO-8601 or free text; returns a relative or ISO date."""
    if not value:
        return ""
    dt = None
    if re.fullmatch(r"\d{8}", value):
        dt = datetime.strptime(value, "%Y%m%d").replace(tzinfo=timezone.utc)
    else:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    days = (datetime.now(timezone.utc) - dt).days
    if days < 1:
        return "today"
    if days < 2:
        return "yesterday"
    if days < 31:
        return f"{days} days ago"
    if days < 365:
        n = days // 30
        return f"{n} month{'s' if n > 1 else ''} ago"
    n = days // 365
    return f"{n} year{'s' if n > 1 else ''} ago"


def fmt_size(n) -> str:
    try:
        n = float(n or 0)
    except (TypeError, ValueError):
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return ""


_CHANNEL_ID = re.compile(r"/channel/(UC[\w-]{22})")


def channel_id_from_url(url: str) -> str:
    m = _CHANNEL_ID.search(url or "")
    return m.group(1) if m else ""


def channel_url(channel_id: str) -> str:
    return f"https://www.youtube.com/channel/{channel_id}"


def classify_url(text: str):
    """Return (kind, url) if `text` looks like a link, else None."""
    text = (text or "").strip()
    if not re.match(r"https?://", text):
        return None
    if re.search(r"youtube\.com/(channel/|@|user/|c/)", text):
        return "channel", text
    if re.search(r"youtube\.com/playlist\?", text):
        return "playlist", text
    return "video", text
