"""Config flow: the device's address (and password, if its web console has one)."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.helpers import instance_id
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import auth_from
from .api import MixpadAuthError, MixpadError, async_get_info
from .const import CONF_PORT_DEFAULT, DOMAIN


class MixpadConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                info = await async_get_info(
                    async_get_clientsession(self.hass),
                    user_input[CONF_HOST],
                    user_input[CONF_PORT],
                    auth_from(user_input),
                )
            except MixpadAuthError:
                errors["base"] = "invalid_auth"
            except MixpadError:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(info["device_id"])
                self._abort_if_unique_id_configured(updates=user_input)
                # A device belongs to one Home Assistant: leave one that another has enrolled alone.
                linked = info.get("ha_instance_id") or ""
                if linked and linked != await instance_id.async_get(self.hass):
                    return self.async_abort(
                        reason="associated_elsewhere",
                        description_placeholders={"instance": info.get("ha_instance_name") or linked},
                    )
                return self.async_create_entry(title=info.get("device_name") or "OpenMixPad", data=user_input)

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST, default=(user_input or {}).get(CONF_HOST, "")): str,
                    vol.Required(CONF_PORT, default=CONF_PORT_DEFAULT): int,
                    vol.Optional(CONF_USERNAME): str,
                    vol.Optional(CONF_PASSWORD): str,
                }
            ),
            errors=errors,
        )
