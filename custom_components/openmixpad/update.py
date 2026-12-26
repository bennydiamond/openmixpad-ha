"""Firmware update: the version on the device against the latest release of the firmware on GitHub.

It only reports. The package is installed from the device's web console.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import aiohttp
from homeassistant.components.update import UpdateDeviceClass, UpdateEntity, UpdateEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MixpadConfigEntry
from .const import CONF_GITHUB_TOKEN, FIRMWARE_REPOSITORY
from .entity import MixpadEntity

_LOGGER = logging.getLogger(__name__)

# Without a token GitHub allows 60 requests an hour from one address. homeassistant.update_entity checks at once.
SCAN_INTERVAL = timedelta(hours=3)

# A package built outside the release workflow is labelled with its build time, in UTC.
_BUILD_STAMP = re.compile(r"\d{4}\.\d{2}\.\d{2}-\d{6}")


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    notes: str
    published: datetime


async def async_fetch_latest_release(session: aiohttp.ClientSession, token: str) -> Release:
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    async with session.get(
        f"https://api.github.com/repos/{FIRMWARE_REPOSITORY}/releases/latest",
        headers=headers,
        timeout=aiohttp.ClientTimeout(total=20),
    ) as response:
        response.raise_for_status()
        data = await response.json()
    return Release(
        version=data["tag_name"],
        url=data["html_url"],
        notes=data.get("body") or "",
        published=datetime.fromisoformat(data["published_at"]),
    )


async def async_setup_entry(
    hass: HomeAssistant, entry: MixpadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([MixpadFirmwareUpdate(entry)])


class MixpadFirmwareUpdate(MixpadEntity, UpdateEntity):
    _attr_should_poll = True
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_supported_features = UpdateEntityFeature.RELEASE_NOTES
    _attr_title = "OpenMixPad firmware"

    def __init__(self, entry: MixpadConfigEntry) -> None:
        super().__init__(entry.runtime_data, "firmware")
        self._attr_translation_key = "firmware"
        self._entry = entry
        self._token: str = entry.options.get(CONF_GITHUB_TOKEN, "")
        self._release: Release | None = None
        self._failed = False

    @property
    def installed_version(self) -> str | None:
        return self.client.state.get("sw_version")

    @property
    def latest_version(self) -> str | None:
        return self._release.version if self._release else None

    @property
    def release_url(self) -> str | None:
        return self._release.url if self._release else None

    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        # A build stamp does not compare with a release number: the release is newer if published after the build.
        if _BUILD_STAMP.fullmatch(installed_version) and self._release:
            built = datetime.strptime(installed_version, "%Y.%m.%d-%H%M%S").replace(tzinfo=UTC)
            return self._release.published > built
        return super().version_is_newer(latest_version, installed_version)

    async def async_release_notes(self) -> str | None:
        return self._release.notes if self._release else None

    async def async_update(self) -> None:
        self._token = self._entry.options.get(CONF_GITHUB_TOKEN, "")
        try:
            self._release = await async_fetch_latest_release(async_get_clientsession(self.hass), self._token)
            self._failed = False
        except (aiohttp.ClientError, TimeoutError, KeyError, ValueError) as err:
            # The last release seen stays. Warn once, not at every check.
            level = logging.DEBUG if self._failed else logging.WARNING
            self._failed = True
            hint = ""
            if isinstance(err, aiohttp.ClientResponseError) and err.status in (401, 404):
                hint = " (a private repository needs a GitHub token: see the integration's options)"
            _LOGGER.log(level, "Could not read the latest release of %s: %s%s", FIRMWARE_REPOSITORY, err, hint)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._entry.add_update_listener(self._async_entry_updated))
        # Not before the entity is added: the setup of the device does not wait for GitHub.
        self.async_schedule_update_ha_state(True)

    async def _async_entry_updated(self, hass: HomeAssistant, entry: MixpadConfigEntry) -> None:
        if entry.options.get(CONF_GITHUB_TOKEN, "") != self._token:
            self.async_schedule_update_ha_state(True)

    @callback
    def _on_client_update(self) -> None:
        # The device page shows the version read at setup: follow an update of the device.
        registry = dr.async_get(self.hass)
        device = registry.async_get(self.device_entry.id) if self.device_entry else None
        if device and self.installed_version and device.sw_version != self.installed_version:
            registry.async_update_device(device.id, sw_version=self.installed_version)
        self.async_write_ha_state()
