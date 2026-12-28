"""Manual capture / upload buttons for the door lock WebDAV backup."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DEVICE_INFO, DOMAIN, LockBackupHub


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    hub: LockBackupHub = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([LockBackupNowButton(hub), LockCaptureNowButton(hub)])


class LockBackupNowButton(ButtonEntity):
    _attr_has_entity_name = True
    _attr_name = "立即上传当前备份片段"
    _attr_unique_id = "lock_cam_webdav_backup_now"
    _attr_device_info = DEVICE_INFO

    def __init__(self, hub: LockBackupHub):
        self.hub = hub

    async def async_press(self) -> None:
        await self.hass.async_add_executor_job(self.hub.backup_now)


class LockCaptureNowButton(ButtonEntity):
    _attr_has_entity_name = True
    _attr_name = "立即抓拍一帧"
    _attr_unique_id = "lock_cam_webdav_capture_now"
    _attr_device_info = DEVICE_INFO

    def __init__(self, hub: LockBackupHub):
        self.hub = hub

    async def async_press(self) -> None:
        await self.hub.capture_now()
