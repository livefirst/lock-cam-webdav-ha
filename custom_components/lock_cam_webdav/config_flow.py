"""Guided config and options flow for read-only camera WebDAV backup."""
from __future__ import annotations

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult

from . import DEFAULT_REMOTE_FOLDER, DOMAIN

WEBDAV_KEYS = (
    "webdav_url", "webdav_user", "webdav_password", "webdav_folder",
    "capture_interval", "capture_timeout", "segment_seconds",
    "playback_fps", "retention_days", "verify_ssl", "backup_enabled",
)


def _webdav_schema(cur: dict | None = None):
    c = cur or {}
    return vol.Schema(
        {
            vol.Required("webdav_url", default=c.get("webdav_url", "")): str,
            vol.Required("webdav_user", default=c.get("webdav_user", "")): str,
            vol.Required("webdav_password", default=c.get("webdav_password", "")): str,
            vol.Optional("webdav_folder", default=c.get("webdav_folder", DEFAULT_REMOTE_FOLDER)): str,
            vol.Optional("capture_interval", default=c.get("capture_interval", 4)): vol.All(
                vol.Coerce(float), vol.Range(min=1, max=120)
            ),
            vol.Optional("capture_timeout", default=c.get("capture_timeout", 10)): vol.All(
                vol.Coerce(int), vol.Range(min=2, max=60)
            ),
            vol.Optional("segment_seconds", default=c.get("segment_seconds", 30)): vol.All(
                vol.Coerce(int), vol.Range(min=5, max=600)
            ),
            vol.Optional("playback_fps", default=c.get("playback_fps", 2)): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=10)
            ),
            vol.Optional("retention_days", default=c.get("retention_days", 7)): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=365)
            ),
            vol.Optional("verify_ssl", default=c.get("verify_ssl", False)): bool,
            vol.Optional("backup_enabled", default=c.get("backup_enabled", True)): bool,
        }
    )


def _test_webdav(url: str, user: str, password: str, verify_ssl: bool) -> None:
    from .webdav import WebDAVClient

    WebDAVClient(url, user, password, verify_ssl=verify_ssl, timeout=10).test()


class LockCamWebdavConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self):
        self._camera_entity = ""

    async def async_step_user(self, user_input=None) -> FlowResult:
        """Pick an existing HA camera entity (read-only)."""
        entities = sorted(self.hass.states.async_entity_ids("camera"))
        if user_input is not None:
            self._camera_entity = str(user_input["camera_entity"])
            await self.async_set_unique_id(f"{DOMAIN}_{self._camera_entity}")
            self._abort_if_unique_id_configured()
            return await self.async_step_webdav()
        if not entities:
            return self.async_show_form(step_id="user", errors={"base": "no_cameras"})
        options = {e: e for e in entities}
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required("camera_entity"): vol.In(options)}),
        )

    async def async_step_webdav(self, user_input=None) -> FlowResult:
        errors = {}
        if user_input is not None:
            if user_input.get("webdav_url") and user_input.get("backup_enabled", True):
                try:
                    await self.hass.async_add_executor_job(
                        _test_webdav,
                        str(user_input["webdav_url"]),
                        str(user_input["webdav_user"]),
                        str(user_input["webdav_password"]),
                        bool(user_input.get("verify_ssl", False)),
                    )
                except Exception:  # noqa: BLE001
                    errors["base"] = "webdav_error"
            if not errors:
                return self.async_create_entry(
                    title=f"门锁画面备份 ({self._camera_entity})",
                    data={"camera_entity": self._camera_entity, **dict(user_input)},
                )
        return self.async_show_form(
            step_id="webdav", errors=errors, data_schema=_webdav_schema()
        )

    async def async_step_import(self, user_input) -> FlowResult:
        entity = str(user_input["camera_entity"])
        await self.async_set_unique_id(f"{DOMAIN}_{entity}")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"门锁画面备份 ({entity})", data=dict(user_input)
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return LockCamWebdavOptionsFlow(config_entry)


class LockCamWebdavOptionsFlow(config_entries.OptionsFlow):
    def __init__(self, entry):
        self._entry = entry

    def _current(self) -> dict:
        return {**self._entry.data, **self._entry.options}

    async def async_step_init(self, user_input=None) -> FlowResult:
        errors = {}
        if user_input is not None:
            if user_input.get("webdav_url") and user_input.get("backup_enabled", True):
                try:
                    await self.hass.async_add_executor_job(
                        _test_webdav,
                        str(user_input["webdav_url"]),
                        str(user_input["webdav_user"]),
                        str(user_input["webdav_password"]),
                        bool(user_input.get("verify_ssl", False)),
                    )
                except Exception:  # noqa: BLE001
                    errors["base"] = "webdav_error"
            if not errors:
                data = {**self._current(), **dict(user_input)}
                data["camera_entity"] = str(user_input["camera_entity"])
                return self.async_create_entry(title="", data=data)
        cur = self._current()
        entities = sorted(set(self.hass.states.async_entity_ids("camera")) | {cur.get("camera_entity", "")})
        entities = [e for e in entities if e]
        schema = _webdav_schema(cur).extend(
            {vol.Required("camera_entity", default=cur.get("camera_entity", "")): vol.In({e: e for e in entities})}
        )
        return self.async_show_form(step_id="init", errors=errors, data_schema=schema)
