"""Minimal WebDAV client and JPEG-frame -> MP4 short-segment recorder.

Self-contained: Python standard library + the ffmpeg binary shipped with Home
Assistant. No third-party packages and no changes to other integrations.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import re
import shutil
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

_LOGGER = logging.getLogger(__name__)


class WebDAVClient:
    """WebDAV client supporting PROPFIND / MKCOL / PUT / DELETE."""

    def __init__(
        self,
        url: str,
        username: str,
        password: str,
        verify_ssl: bool = True,
        timeout: int = 90,
    ) -> None:
        self.base = str(url).rstrip("/") + "/"
        self.username = username
        self.password = password
        self.verify_ssl = verify_ssl
        self.timeout = timeout
        self._opener = self._build_opener()

    def _build_opener(self):
        ctx = None if self.verify_ssl else ssl._create_unverified_context()
        pm = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        pm.add_password(None, self.base, self.username, self.password)
        handlers = [urllib.request.HTTPBasicAuthHandler(pm)]
        if ctx is not None:
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
        return urllib.request.build_opener(*handlers)

    def request(self, method: str, rel_path: str, data: bytes | None = None, content_type: str | None = None):
        url = self.base + str(rel_path).lstrip("/")
        headers = {}
        if content_type:
            headers["Content-Type"] = content_type
        if method == "PROPFIND":
            headers["Depth"] = "1"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        with self._opener.open(req, timeout=self.timeout) as resp:
            return resp.read()

    def test(self) -> bool:
        self.request("PROPFIND", "")
        return True

    def ensure_dir(self, rel_dir: str) -> None:
        cur = []
        for part in [p for p in str(rel_dir).strip("/").split("/") if p]:
            cur.append(part)
            try:
                self.request("MKCOL", "/".join(cur) + "/")
            except urllib.error.HTTPError as ex:
                if ex.code not in (405, 301, 302):
                    raise

    def put(self, rel_path: str, data: bytes, content_type: str = "video/mp4") -> None:
        parent = str(rel_path).rsplit("/", 1)[0] if "/" in str(rel_path) else ""
        if parent:
            self.ensure_dir(parent)
        self.request("PUT", rel_path, data=data, content_type=content_type)

    def rel_from_href(self, href: str) -> str:
        """Convert a WebDAV href to a path relative to the configured base."""
        path = urllib.parse.unquote(urllib.parse.urlparse(href).path)
        base_path = urllib.parse.urlparse(self.base).path.rstrip("/")
        if base_path and (path == base_path or path.startswith(base_path + "/")):
            path = path[len(base_path):]
        return path.lstrip("/")

    def list_files(self, rel_dir: str) -> list[tuple[str, str]]:
        try:
            raw = self.request("PROPFIND", rel_dir.rstrip("/") + "/")
        except urllib.error.HTTPError as ex:
            if ex.code == 404:
                return []
            raise
        out = []
        for resp in ET.fromstring(raw):
            href, modified, is_dir = "", "", False
            for child in resp:
                tag = child.tag.split("}")[-1]
                if tag == "href":
                    href = child.text or ""
                elif tag == "propstat":
                    for prop in child:
                        for item in prop:
                            ptag = item.tag.split("}")[-1]
                            if ptag in ("getlastmodified", "lastmodified"):
                                modified = item.text or ""
                            elif ptag == "resourcetype":
                                is_dir = any(g.tag.split("}")[-1] == "collection" for g in item)
            if href and not is_dir and not href.endswith("/"):
                out.append((self.rel_from_href(href), modified))
        return out

    def delete(self, rel_path: str) -> None:
        self.request("DELETE", rel_path)


class JpegSegmentRecorder:
    """Buffer captured JPEG frames and upload short H.264 MP4 segments to WebDAV."""

    def __init__(
        self,
        client: WebDAVClient,
        work_dir: str,
        remote_dir: str,
        segment_seconds: int = 30,
        retention_days: int = 7,
        playback_fps: int = 2,
        ffmpeg: str = "ffmpeg",
    ) -> None:
        self.client = client
        self.work_dir = work_dir
        self.remote_dir = str(remote_dir).strip("/") or "lock_cam_backup"
        self.segment_seconds = max(5, int(segment_seconds))
        self.retention_days = max(1, int(retention_days))
        self.playback_fps = max(1, min(10, int(playback_fps)))
        self.ffmpeg = ffmpeg
        self.enabled = False
        self._lock = threading.Lock()
        self._frame_dir: str | None = None
        self._seq = 0
        self._started = 0.0
        self._stop = threading.Event()
        self._upload_now = threading.Event()
        self.status = {
            "enabled": False,
            "segments": 0,
            "last_upload": None,
            "last_error": None,
            "pending_frames": 0,
        }
        os.makedirs(self.work_dir, exist_ok=True)
        threading.Thread(target=self._worker, name="lock_cam_webdav", daemon=True).start()

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            if self.enabled == enabled:
                return
            self.enabled = enabled
            self.status["enabled"] = enabled
            if not enabled:
                self._close_dir()
            else:
                self._started = time.monotonic()
        if enabled:
            self._upload_now.set()

    def stop(self) -> None:
        self._stop.set()
        self._upload_now.set()

    def flush(self) -> None:
        self._upload_now.set()

    def feed(self, jpeg: bytes) -> None:
        """Store one newly captured JPEG frame (duplicated to playback_fps)."""
        if not jpeg or not self.enabled:
            return
        with self._lock:
            if self._frame_dir is None:
                self._start_dir()
            try:
                for _ in range(self.playback_fps):
                    self._seq += 1
                    path = os.path.join(self._frame_dir, f"frame_{self._seq:05d}.jpg")
                    with open(path, "wb") as f:
                        f.write(jpeg)
                self.status["pending_frames"] = (self._seq + self.playback_fps - 1) // self.playback_fps
            except OSError as ex:
                self.status["last_error"] = str(ex)
                self._close_dir()

    def _start_dir(self) -> None:
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        self._frame_dir = os.path.join(self.work_dir, f"seg_{stamp}")
        os.makedirs(self._frame_dir, exist_ok=True)
        self._seq = 0
        self._started = time.monotonic()

    def _close_dir(self) -> None:
        self._frame_dir = None

    def _rotate(self, force: bool = False):
        if not force and time.monotonic() - self._started < self.segment_seconds:
            return None
        with self._lock:
            if not self._frame_dir or self._seq == 0:
                return None
            path = self._frame_dir
            frames = (self._seq + self.playback_fps - 1) // self.playback_fps
            elapsed = max(1.0, time.monotonic() - self._started)
            self._frame_dir = None
            self._seq = 0
            self.status["pending_frames"] = 0
            self._started = time.monotonic()
            if self.enabled:
                self._start_dir()
            return path, frames, elapsed

    def _worker(self) -> None:
        while not self._stop.is_set():
            manual = self._upload_now.wait(min(1.0, max(0.2, self.segment_seconds / 4)))
            self._upload_now.clear()
            try:
                item = self._rotate(force=manual)
                if item:
                    self._finalize_and_upload(*item)
                if self.enabled and time.time() - self.status.get("_last_prune", 0) > 3600:
                    self.status["_last_prune"] = time.time()
                    self._prune()
            except Exception as ex:  # noqa: BLE001
                self.status["last_error"] = str(ex)
                _LOGGER.warning("门锁摄像头 WebDAV 备份失败: %s", ex)

    def _finalize_and_upload(self, frame_dir: str, frames: int, elapsed: float) -> None:
        mp4_path = frame_dir + ".mp4"
        try:
            proc = subprocess.run(
                [
                    self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                    "-framerate", str(self.playback_fps),
                    "-i", os.path.join(frame_dir, "frame_%05d.jpg"),
                    "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-movflags", "+faststart", mp4_path,
                ],
                capture_output=True,
                timeout=180,
                check=False,
            )
            if proc.returncode != 0 or not os.path.exists(mp4_path):
                raise RuntimeError(proc.stderr.decode(errors="replace")[:300] or "ffmpeg 编码失败")
            with open(mp4_path, "rb") as f:
                data = f.read()
            if len(data) < 1024:
                raise RuntimeError("生成的 MP4 过小，跳过上传")
            now = dt.datetime.now()
            rel = f"{self.remote_dir}/{now:%Y-%m-%d}/{now:%H%M%S}.mp4"
            self.client.put(rel, data)
            self.status["segments"] += 1
            self.status["last_upload"] = now.isoformat(timespec="seconds")
            self.status["last_error"] = None
            _LOGGER.debug("门锁备份已上传 %s (%d 字节, %d 帧)", rel, len(data), frames)
        finally:
            shutil.rmtree(frame_dir, ignore_errors=True)
            try:
                if os.path.exists(mp4_path):
                    os.remove(mp4_path)
            except OSError:
                pass

    def _prune(self) -> None:
        cutoff = time.time() - self.retention_days * 86400
        root = self.remote_dir.rstrip("/")
        try:
            date_dirs = self.client.request("PROPFIND", root + "/")
        except urllib.error.HTTPError as ex:
            if ex.code == 404:
                return
            raise
        for resp in ET.fromstring(date_dirs):
            href = ""
            for child in resp:
                if child.tag.split("}")[-1] == "href":
                    href = child.text or ""
                    break
            if not href or not href.endswith("/"):
                continue
            name = href.rstrip("/").rsplit("/", 1)[-1]
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", name):
                continue
            try:
                day = dt.datetime.strptime(name, "%Y-%m-%d").timestamp()
            except ValueError:
                continue
            if day < cutoff:
                try:
                    self.client.request("DELETE", self.client.rel_from_href(href))
                except Exception as ex:  # noqa: BLE001
                    _LOGGER.debug("清理远端旧目录失败 %s: %s", href, ex)
