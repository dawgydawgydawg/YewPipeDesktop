# YewPipe Desktop

A **YouTube front end for the Linux desktop, modelled on [NewPipe](https://github.com/TeamNewPipe/NewPipe)**: a
lightweight, privacy-friendly YouTube client. It is an independent project, not affiliated with or endorsed by
TeamNewPipe, YouTube or Google. No Google account, no API key, no ads, no tracking – everything
(subscriptions, history, playlists) is stored locally in SQLite under `~/.local/share/yewpipe-desktop/`.

Built with Python, Qt 6 (PySide6) and [yt-dlp](https://github.com/yt-dlp/yt-dlp) (the Python counterpart of
NewPipeExtractor). It is a clean-room reimplementation – no NewPipe source code is used.

## Features (mapped to NewPipe)

| NewPipe                         | YewPipe Desktop                                                        |
|---------------------------------|------------------------------------------------------------------------|
| Trending kiosk                  | Trending page (falls back to a search if YouTube hides the kiosk)      |
| Search + suggestions + filters  | Search with live suggestions, All/Videos/Channels/Playlists, load more |
| (new) Filter & sort results      | Filter box + sort menu (date, views, duration, title, channel) on every list; `Ctrl+F` |
| Open YouTube links              | Paste any video/channel/playlist link in the search box (or `Ctrl+Shift+V`, or pass it as an argument) |
| Subscriptions & Feed            | Local subscriptions, feed built from public channel RSS (no login)     |
| Import/export subscriptions     | NewPipe JSON (compatible) and Google Takeout CSV import                |
| Local playlists                 | Create / rename / delete, play all                                     |
| Watch history, resume position  | Yes, with resume and per-item removal                                  |
| Play queue                      | Yes (queue panel, next/prev, autoplay)                                 |
| Fullscreen player               | Video fills the screen; moving the mouse shows translucent controls that hide again after 2.5 s (libmpv engines) |
| Background (audio-only) player  | ♪ button + mini-bar that keeps playing while you browse                |
| Popup player                    | ⧉ always-on-top floating window (Qt engine only)                       |
| Playback speed, quality picker  | Yes                                                                    |
| Downloader                      | Video (choose resolution) or audio (m4a/mp3/opus) via yt-dlp + ffmpeg |
| Open in other player            | External **mpv** window                                                |
| Proxy / Tor                     | Settings → Network proxy (e.g. `socks5://127.0.0.1:9050`)              |

Other sites supported by yt-dlp (PeerTube, SoundCloud, …) work when you paste a link, but only YouTube has
browsing pages. SponsorBlock, comments, related videos and login-based features are **not** implemented.

## Install

Packages are attached to each [release](https://github.com/dawgydawgydawg/YewPipeDesktop/releases).

**Debian, Ubuntu, Mint, Pop!_OS …**

```bash
sudo apt install ./yewpipe-desktop_0.1.1_all.deb
```

**Fedora, openSUSE**

```bash
sudo dnf install ./yewpipe-desktop-0.1.1-1.noarch.rpm          # openSUSE: sudo zypper install --allow-unsigned-rpm ...
```

Both packages download the Python dependencies (about 200 MB) into a private virtualenv at
`/opt/yewpipe-desktop/venv` while they install, so an internet connection is required. They pull in the system
libraries they need (including libmpv). Then start **YewPipe Desktop** from the app menu or run `yewpipe-desktop`.
Keep the extractor current when YouTube changes: `sudo yewpipe-desktop-update`.
Uninstall: `sudo apt remove yewpipe-desktop` or `sudo dnf remove yewpipe-desktop` (your data in
`~/.local/share/yewpipe-desktop` is kept).

**Flatpak** (any distribution; not on Flathub yet, so build it yourself)

```bash
flatpak install flathub org.flatpak.Builder
flatpak run org.flatpak.Builder --user --install --force-clean --install-deps-from=flathub \
    build-flatpak packaging/flatpak/io.github.dawgydawgydawg.YewPipeDesktop.yaml
flatpak run io.github.dawgydawgydawg.YewPipeDesktop
```

The Flatpak carries libmpv, yt-dlp and a JavaScript runtime inside it; yt-dlp is updated with new Flatpak builds.

### Building the packages

```bash
./packaging/build-deb.sh          # needs dpkg-deb   -> dist/yewpipe-desktop_<version>_all.deb
./packaging/build-rpm.sh          # needs rpmbuild   -> dist/yewpipe-desktop-<version>-1.noarch.rpm
./packaging/container-test.sh     # needs podman: builds both in clean containers, installs and starts each
```

Pushing a tag such as `v0.1.0` makes GitHub build, test and publish both packages as a release.

## Run from source

```bash
./run.sh                 # first run creates a private .venv and installs the Python dependencies
./run.sh --mock          # offline demo with fake data (no network)
./install.sh             # installs a launcher + menu entry for the current user
```

### Video playback engines

YouTube serves HD video and audio as *separate* streams, which Qt's built-in player cannot combine, so by itself
it often plays **audio only**. YewPipe Desktop therefore plays through **libmpv** (embedded in the window):

```bash
sudo apt install libmpv2 ffmpeg      # Debian/Ubuntu   (Fedora: mpv-libs ffmpeg · Arch: mpv ffmpeg)
```

*Settings → Video engine* (restart to apply):

| Engine | Notes |
|---|---|
| **Automatic** (default) | libmpv with OpenGL; if OpenGL is unusable it falls back to libmpv software rendering, then Qt |
| libmpv, OpenGL | Fastest, all qualities/codecs |
| libmpv, software rendering | Use this if the video area stays **black** (broken GPU drivers, VMs). CPU based: fine to 1080p |
| Qt Multimedia | No extra install, but only combined audio+video streams (≤360p/720p, sometimes none) and no fullscreen on some setups; supports the popup player |

The **mpv ↗** button opens the video in a separate mpv window (`sudo apt install mpv`).
Other optional tools: **ffmpeg** (merging downloads, mp3/opus extraction).

YouTube currently requires a JavaScript runtime for yt-dlp (`yt-dlp[default]` + `deno` or `node`); see the
[yt-dlp EJS wiki](https://github.com/yt-dlp/yt-dlp/wiki/EJS). If loading videos stops working, update yt-dlp:
`pip install -U yt-dlp`. Set `YEWPIPE_MPV_LOG=1` to print libmpv's log when debugging playback.

## Keyboard shortcuts

`Ctrl+L` search · `Ctrl+F` filter results · `Alt+←` back · `F5` refresh · `Space`/`K` play-pause · `←/→` or `J/L` seek 10 s ·
`↑/↓` volume · `M` mute · `F` fullscreen · `Shift+N / Shift+P` next / previous

## Development

```bash
pip install pytest
python -m pytest tests/                                   # unit tests
QT_QPA_PLATFORM=offscreen python tests/smoke.py /tmp/out  # headless UI walk-through + screenshots
SMOKE_ENGINE=mpv-sw|qt|auto  ...                          # pick the playback engine to exercise
```

Layout: `engines.py` (libmpv GL/software + Qt playback), `extractor.py` (yt-dlp/RSS), `mock.py` (offline backend), `db.py` (SQLite), `models.py` (list model,
delegate, thumbnail cache), `pages.py`, `player.py`, `downloads.py`, `app.py` (main window).

Licensed GPL-3.0-or-later, like NewPipe.
