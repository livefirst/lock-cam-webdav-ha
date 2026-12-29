"""Read-only Home Assistant camera -> WebDAV MP4 backup integration.

Does not modify, wrap or depend on any other camera integration (including Tuya).
It only reads JPEG frames from an existing HA camera entity via the standard
camera component, then encodes and uploads short MP4 segments to WebDAV.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging

import voluptuous as vol

from homeassistant.components import camera
from homeassistant.config_entries import ConfigEntry, SOURCE_IMPORT
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.typing import ConfigType

from .backup_playback import BackupPlayback, register_playback_views
from .webdav import JpegSegmentRecorder, WebDAVClient

_LOGGER = logging.getLogger(__name__)

DOMAIN = "lock_cam_webdav"
PLATFORMS = ("switch", "button", "sensor")
DEFAULT_REMOTE_FOLDER = "lock_cam_backup"
CONFIG_SCHEMA = vol.Schema(
    {
        vol.Optional(DOMAIN): vol.Schema(
            {
                vol.Required("camera_entity"): str,
                vol.Optional("webdav_url", default=""): str,
                vol.Optional("webdav_user", default=""): str,
                vol.Optional("webdav_password", default=""): str,
                vol.Optional("webdav_folder", default=DEFAULT_REMOTE_FOLDER): str,
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
)
DEVICE_INFO = {
    "identifiers": {(DOMAIN, "lock_camera_webdav_backup")},
    "name": "门锁摄像头 WebDAV 备份",
    "manufacturer": "Home Assistant / lock_cam_webdav",
    "model": "只读摄像头画面备份",
}


class LockBackupHub:
    """Polls an existing HA camera entity and feeds a WebDAV segment recorder."""

    def __init__(self, hass: HomeAssistant, options: dict):
        self.hass = hass
        self.options = dict(options)
        self.entity_id: str = str(options.get("camera_entity", ""))
        self.interval = max(4.0, min(3600.0, float(options.get("capture_interval", 4))))
        self.timeout = max(2, int(options.get("capture_timeout", 10)))
        self.webdav: WebDAVClient | None = None
        self.recorder: JpegSegmentRecorder | None = None
        self._task: asyncio.Task | None = None
        self._last_hash: bytes | None = None
        self.status = {
            "camera_entity": self.entity_id,
            "backup_enabled": False,
            "frames": 0,
            "last_capture": None,
            "last_upload": None,
            "segments": 0,
            "last_error": None,
            "folder": str(options.get("webdav_folder") or DEFAULT_REMOTE_FOLDER),
            "capture_interval": int(round(self.interval)),
            "capture_interval_unit": str(options.get("capture_interval_unit") or "秒"),
            "capture_interval_value": int(options.get("capture_interval_value") or round(self.interval)),
        }

    def start(self) -> None:
        self._task = self.hass.async_create_background_task(
            self._run(), "lock_cam_webdav_backup"
        )

    def stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None
        if self.recorder:
            self.recorder.stop()

    def configure_backup(self, options: dict, enable: bool = False) -> bool:
        self.options.update(options)
        if "capture_interval" in options:
            self.interval = max(4.0, min(3600.0, float(options["capture_interval"])))
            self.status["capture_interval"] = int(round(self.interval))
            self.status["capture_interval_unit"] = str(options.get("capture_interval_unit") or self.status["capture_interval_unit"])
            self.status["capture_interval_value"] = int(options.get("capture_interval_value") or self.status["capture_interval_value"])
        if self.recorder:
            self.recorder.stop()
            self.recorder = None
        url = str(options.get("webdav_url", "")).strip()
        user = str(options.get("webdav_user", "")).strip()
        pwd = str(options.get("webdav_password", ""))
        if not (url and user and pwd):
            self.webdav = None
            self.status["backup_enabled"] = False
            return False
        self.webdav = WebDAVClient(
            url, user, pwd,
            verify_ssl=bool(options.get("verify_ssl", False)),
        )
        self.status["folder"] = str(options.get("webdav_folder") or DEFAULT_REMOTE_FOLDER)
        self.recorder = JpegSegmentRecorder(
            self.webdav,
            work_dir=self.hass.config.path("tmp_backups", "lock_cam_webdav"),
            remote_dir=self.status["folder"],
            segment_seconds=int(options.get("segment_seconds", 30)),
            retention_days=int(options.get("retention_days", 7)),
            playback_fps=int(options.get("playback_fps", 2)),
        )
        playback = self.hass.data.get(DOMAIN, {}).get("playback")
        if playback:
            playback.client = self.webdav
            playback.remote_dir = self.status["folder"]
            playback.default_duration = self.recorder.segment_seconds
            with playback._lock:
                playback._days_cache = (0.0, [])
                playback._timeline_cache.clear()
        if enable:
            self.recorder.set_enabled(True)
        self.status["backup_enabled"] = enable
        return True

    def set_backup_enabled(self, enabled: bool) -> None:
        if enabled and self.recorder is None:
            if not self.configure_backup(self.options, False):
                raise HomeAssistantError("请先在集成选项中配置 WebDAV 地址、账号和密码")
        if self.recorder:
            self.recorder.set_enabled(enabled)
        self.status["backup_enabled"] = enabled

    def backup_now(self) -> None:
        if self.recorder is None:
            raise HomeAssistantError("WebDAV 备份未配置")
        self.recorder.flush()

    async def capture_now(self) -> bool:
        return await self._capture()

    async def _capture(self) -> bool:
        try:
            image = await camera.async_get_image(
                self.hass, self.entity_id, timeout=self.timeout
            )
        except Exception as ex:  # noqa: BLE001
            self.status["last_error"] = f"读取摄像头失败: {ex}"
            _LOGGER.debug("读取摄像头 %s 失败: %s", self.entity_id, ex)
            return False
        data = image.content
        if not data:
            return False
        digest = hashlib.sha256(data).digest()
        if digest == self._last_hash:
            return False
        self._last_hash = digest
        self.status["frames"] += 1
        import datetime as dt
        self.status["last_capture"] = dt.datetime.now().isoformat(timespec="seconds")
        self.status["last_error"] = None
        if self.recorder is not None:
            await self.hass.async_add_executor_job(self.recorder.feed, data)
            self._sync_recorder_status()
        return True

    def _sync_recorder_status(self) -> None:
        if self.recorder is None:
            return
        st = self.recorder.status
        self.status["backup_enabled"] = st["enabled"]
        self.status["segments"] = st["segments"]
        self.status["last_upload"] = st["last_upload"]
        if st.get("last_error"):
            self.status["last_error"] = st["last_error"]

    async def _run(self) -> None:
        while True:
            try:
                if self.recorder is not None and self.recorder.enabled:
                    await self._capture()
                self._sync_recorder_status()
            except asyncio.CancelledError:
                raise
            except Exception as ex:  # noqa: BLE001
                self.status["last_error"] = str(ex)
            await asyncio.sleep(self.interval)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    opts = config.get(DOMAIN)
    if opts:
        hass.async_create_task(
            hass.config_entries.flow.async_init(
                DOMAIN, context={"source": SOURCE_IMPORT}, data=dict(opts)
            )
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    data = {**entry.data, **entry.options}
    entity_id = data.get("camera_entity")
    if not entity_id:
        _LOGGER.error("请选择要备份的摄像头实体")
        return False
    hub = LockBackupHub(hass, data)
    if data.get("webdav_url"):
        hub.configure_backup(data, enable=bool(data.get("backup_enabled", False)))
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = hub
    if "playback" not in hass.data[DOMAIN]:
        playback = BackupPlayback(
            hass,
            None,
            str(data.get("webdav_folder") or DEFAULT_REMOTE_FOLDER),
            cache_name="lock_cam_playback",
            default_duration=float(data.get("segment_seconds", 30)),
            transcode_hevc=False,
        )
        hass.data[DOMAIN]["playback"] = playback
        register_playback_views(hass, playback, DOMAIN)
    hub.configure_backup(data, enable=bool(data.get("backup_enabled", False)))
    hub.start()

    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers=DEVICE_INFO["identifiers"],
        name=DEVICE_INFO["name"],
        manufacturer=DEVICE_INFO["manufacturer"],
        model=DEVICE_INFO["model"],
    )

    async def handle_backup_now(call):
        await hass.async_add_executor_job(hub.backup_now)

    async def handle_capture_now(call):
        await hub.capture_now()

    async def handle_set_interval(call):
        unit = str(call.data.get("unit", "秒"))
        value = int(call.data["value"])
        secs = value * 60 if unit == "分" else value
        if unit not in ("秒", "分") or not (4 <= secs <= 3600):
            raise HomeAssistantError("抓拍间隔须在 4 秒至 60 分钟之间（秒：4-3600，分：1-60）")
        if hub.recorder is not None and hub.recorder.enabled:
            await hass.async_add_executor_job(hub.backup_now)
        opts = {
            **entry.options,
            "capture_interval": secs,
            "capture_interval_unit": unit,
            "capture_interval_value": value,
        }
        hass.config_entries.async_update_entry(entry, options=opts)

    for name, handler in (("backup_now", handle_backup_now), ("capture_now", handle_capture_now)):
        if not hass.services.has_service(DOMAIN, name):
            hass.services.async_register(DOMAIN, name, handler, schema=vol.Schema({}))
    if not hass.services.has_service(DOMAIN, "set_capture_interval"):
        hass.services.async_register(
            DOMAIN,
            "set_capture_interval",
            handle_set_interval,
            schema=vol.Schema({
                vol.Optional("unit", default="秒"): vol.In(("秒", "分")),
                vol.Required("value"): vol.All(vol.Coerce(int), vol.Range(min=1, max=3600)),
            }),
        )

    await hass.config_entries.async_forward_entry_setups(entry, list(PLATFORMS))
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, list(PLATFORMS))
    if unloaded:
        hub = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        if hub:
            hub.stop()
    return unloaded
