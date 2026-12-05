from __future__ import annotations

import itertools
import os
import shutil

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from .extractor import JS_RUNTIMES, UA, backend

_ids = itertools.count(1)


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, url, title, mode, height, out_dir, audio_format):
        self.id = next(_ids)
        self.url, self.title, self.mode, self.height = url, title, mode, height
        self.out_dir, self.audio_format = out_dir, audio_format
        self.status, self.progress, self.path, self.error = "queued", 0.0, "", ""
        self.cancel = False

    @property
    def label(self):
        return "audio" if self.mode == "audio" else (f"{self.height}p" if self.height else "best")


class _Runner(QRunnable):
    def __init__(self, mgr, job):
        super().__init__()
        self.mgr, self.job = mgr, job

    def run(self):
        import yt_dlp
        job = self.job

        def hook(d):
            if job.cancel:
                raise Cancelled()
            if d["status"] == "downloading":
                tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                if tot:
                    job.progress = min(d.get("downloaded_bytes", 0) / tot * 100, 99.9)
                job.status = "downloading"
                self.mgr.changed.emit(job)
            elif d["status"] == "finished":
                job.path = d.get("filename", job.path)
                job.status = "processing"
                self.mgr.changed.emit(job)

        have_ffmpeg = shutil.which("ffmpeg") is not None
        os.makedirs(job.out_dir, exist_ok=True)
        opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "progress_hooks": [hook],
                "outtmpl": os.path.join(job.out_dir, "%(title).150B [%(id)s].%(ext)s"),
                "http_headers": {"User-Agent": UA}, "restrictfilenames": False,
                "js_runtimes": JS_RUNTIMES}
        if backend.proxy:
            opts["proxy"] = backend.proxy
        if job.mode == "audio":
            opts["format"] = "bestaudio[ext=m4a]/bestaudio/best"
            if have_ffmpeg and job.audio_format != "m4a":
                opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": job.audio_format}]
        else:
            h = f"[height<={job.height}]" if job.height else ""
            opts["format"] = (f"bv*{h}+ba/b{h}" if have_ffmpeg else f"b{h}/b")
            if have_ffmpeg:
                opts["merge_output_format"] = "mp4" if job.height and job.height <= 1080 else "mkv"
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([job.url])
            job.status, job.progress = "done", 100.0
        except Cancelled:
            job.status = "cancelled"
        except Exception as e:  # noqa: BLE001
            if job.cancel:
                job.status = "cancelled"
            else:
                job.status, job.error = "failed", str(e).replace("ERROR: ", "").splitlines()[0][:200]
        self.mgr.changed.emit(job)


class DownloadManager(QObject):
    changed = Signal(object)
    added = Signal(object)

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.jobs: list[Job] = []
        self.pool = QThreadPool()
        self.pool.setMaxThreadCount(2)

    def start(self, url, title, mode="video", height=0):
        job = Job(url, title, mode, height, self.settings.get("download_dir"), self.settings.get("audio_format"))
        self.jobs.append(job)
        self.added.emit(job)
        self.pool.start(_Runner(self, job))
        return job

    def cancel(self, job):
        job.cancel = True
        if job.status == "queued":
            job.status = "cancelled"
            self.changed.emit(job)
