"""Status sensor for the door lock camera WebDAV backup."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import DEVICE_INFO, DOMAIN, LockBackupHub


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    hub: LockBackupHub = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([LockBackupStatusSensor(hub)])


class LockBackupStatusSensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_name = "备份状态"
    _attr_unique_id = "lock_cam_webdav_status"
    _attr_device_info = DEVICE_INFO

    def __init__(self, hub: LockBackupHub):
        self.hub = hub

    @property
    def native_value(self):
        if self.hub.status.get("last_error"):
            return "error"
        return "on" if self.hub.status.get("backup_enabled") else "off"

    @property
    def extra_state_attributes(self):
        return dict(self.hub.status)
