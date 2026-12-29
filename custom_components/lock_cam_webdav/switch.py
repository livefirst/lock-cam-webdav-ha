"""Runtime WebDAV backup switch for the door lock camera."""
from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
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
    async_add_entities([LockBackupSwitch(hub)])


class LockBackupSwitch(SwitchEntity):
    _attr_has_entity_name = True
    _attr_name = "WebDAV 实时备份"
    _attr_unique_id = "lock_cam_webdav_backup_switch"
    _attr_device_info = DEVICE_INFO

    def __init__(self, hub: LockBackupHub):
        self.hub = hub

    @property
    def is_on(self) -> bool:
        return bool(self.hub.status.get("backup_enabled"))

    @property
    def extra_state_attributes(self):
        s = self.hub.status
        return {
            "camera_entity": s.get("camera_entity"),
            "frames": s.get("frames"),
            "last_capture": s.get("last_capture"),
            "last_upload": s.get("last_upload"),
            "segments": s.get("segments"),
            "last_error": s.get("last_error"),
            "folder": s.get("folder"),
            "capture_interval": s.get("capture_interval"),
            "capture_interval_unit": s.get("capture_interval_unit"),
            "capture_interval_value": s.get("capture_interval_value"),
        }

    async def async_turn_on(self, **kwargs) -> None:
        await self.hass.async_add_executor_job(self.hub.set_backup_enabled, True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        await self.hass.async_add_executor_job(self.hub.set_backup_enabled, False)
        self.async_write_ha_state()
