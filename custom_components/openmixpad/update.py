"""Firmware update: the version on the device against the latest release of the firmware on GitHub.

Installing downloads the release's package here and uploads it to the device, which then applies it. The device needs
no internet access for it.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urljoin

import aiohttp
from awesomeversion import AwesomeVersion
from homeassistant.components.update import UpdateDeviceClass, UpdateEntity, UpdateEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MixpadConfigEntry
from .api import MixpadError
from .const import CONF_GITHUB_TOKEN, FIRMWARE_REPOSITORY
from .entity import MixpadEntity

_LOGGER = logging.getLogger(__name__)

# Without a token GitHub allows 60 requests an hour from one address. homeassistant.update_entity checks at once.
SCAN_INTERVAL = timedelta(hours=3)

# A package built outside the release workflow is labelled with its build time, in UTC.
_BUILD_STAMP = re.compile(r"\d{4}\.\d{2}\.\d{2}-\d{6}")

# The package profile Home Assistant installs: the one that replaces the whole firmware.
_PROFILE = "full"

# Seconds between two looks at the device's updater, and the longest an update (download, install, restart) may take.
INSTALL_POLL = 3.0
INSTALL_TIMEOUT = 900.0

_POWER_WARNING = (
    '<ha-alert alert-type="warning">Do not restart, remove power from, or otherwise interrupt the device while the '
    "update is in progress.</ha-alert>"
)


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    notes: str
    published: datetime
    # The release's metadata file for the device's updater; empty when the release has none, so it cannot be installed.
    manifest_url: str = ""


async def async_fetch_latest_release(session: aiohttp.ClientSession, token: str, beta: bool = False) -> Release:
    """The newest stable release, or with `beta` the highest version, pre-releases included."""
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    path = "releases?per_page=30" if beta else "releases/latest"
    async with session.get(
        f"https://api.github.com/repos/{FIRMWARE_REPOSITORY}/{path}",
        headers=headers,
        timeout=aiohttp.ClientTimeout(total=20),
    ) as response:
        response.raise_for_status()
        data = await response.json()
    if beta:
        published = [release for release in data if not release.get("draft")]
        if not published:
            raise ValueError("no release published")
        data = max(published, key=lambda release: AwesomeVersion(release["tag_name"]))
    manifest = f"openmixpad-{data['tag_name']}-{_PROFILE}.json"
    return Release(
        version=data["tag_name"],
        url=data["html_url"],
        notes=data.get("body") or "",
        published=datetime.fromisoformat(data["published_at"]),
        manifest_url=next(
            (asset["browser_download_url"] for asset in data.get("assets", []) if asset["name"] == manifest), ""
        ),
    )


async def async_download_package(session: aiohttp.ClientSession, manifest_url: str) -> bytes:
    """The package a release's metadata file names, checked against the SHA-256 it gives."""
    timeout = aiohttp.ClientTimeout(total=600)
    async with session.get(manifest_url, timeout=timeout) as response:
        response.raise_for_status()
        manifest = await response.json(content_type=None)
    expected = str(manifest["package_sha256"]).lower()
    async with session.get(urljoin(manifest_url, manifest["package_url"]), timeout=timeout) as response:
        response.raise_for_status()
        package = await response.read()
    if hashlib.sha256(package).hexdigest() != expected:
        raise ValueError("the downloaded package does not match its SHA-256")
    return package


async def async_setup_entry(
    hass: HomeAssistant, entry: MixpadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([MixpadFirmwareUpdate(entry)])


class MixpadFirmwareUpdate(MixpadEntity, UpdateEntity):
    _attr_should_poll = True
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_title = "OpenMixPad firmware"

    def __init__(self, entry: MixpadConfigEntry) -> None:
        super().__init__(entry.runtime_data, "firmware")
        self._attr_translation_key = "firmware"
        self._entry = entry
        self._token: str = entry.options.get(CONF_GITHUB_TOKEN, "")
        self._release: Release | None = None
        self._beta = False
        self._failed = False

    @property
    def supported_features(self) -> UpdateEntityFeature:
        features = UpdateEntityFeature.RELEASE_NOTES
        if self._release and self._release.manifest_url:
            features |= UpdateEntityFeature.INSTALL | UpdateEntityFeature.PROGRESS
        return features

    @property
    def available(self) -> bool:
        # The device restarts during an update: keep showing the progress instead of "unavailable".
        return bool(self._attr_in_progress) or super().available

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
        if not self._release:
            return None
        if not self._release.manifest_url:
            return self._release.notes
        return f"{_POWER_WARNING}\n\n{self._release.notes}"

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        release = self._release
        if not release or not release.manifest_url:
            raise HomeAssistantError("The latest release has no package that the device can install")
        if self._attr_in_progress:
            raise HomeAssistantError("An update is already being installed")
        self._attr_in_progress = True
        self._attr_update_percentage = None
        self.async_write_ha_state()
        try:
            try:
                package = await async_download_package(async_get_clientsession(self.hass), release.manifest_url)
            except (aiohttp.ClientError, TimeoutError, KeyError, TypeError, ValueError) as err:
                raise MixpadError(f"Home Assistant could not download it: {str(err) or type(err).__name__}") from err
            await self.client.async_upload_package(package)
            await self.client.async_request("POST", "/api/update/install", {"source": "upload"})
            await self._async_follow_install(release.version)
        except MixpadError as err:
            raise HomeAssistantError(f"The device could not install {release.version}: {err}") from err
        finally:
            self._attr_in_progress = False
            self._attr_update_percentage = None
            self.async_write_ha_state()

    async def _async_follow_install(self, version: str) -> None:
        """Return once the device runs `version` and its updater is done; raise if it fails or never gets there.

        The version alone is not enough: the device records it before it has checked that the new software starts.
        """
        phase = ""
        try:
            async with asyncio.timeout(INSTALL_TIMEOUT):
                while True:
                    await asyncio.sleep(INSTALL_POLL)
                    try:
                        status = await self.client.async_request("GET", "/api/update/status")
                    except MixpadError:
                        continue  # the web server restarts, and then the whole device
                    phase = status.get("phase", "")
                    if phase == "failed":
                        raise MixpadError(status.get("error") or status.get("step") or "the update failed")
                    # "idle" is what a restarted device says: its progress file does not survive the restart.
                    if phase in ("idle", "complete") and self.client.connected and self.installed_version == version:
                        return
                    percentage = status.get("progress") if phase == "installing" else None
                    if percentage != self._attr_update_percentage:
                        self._attr_update_percentage = percentage
                        self.async_write_ha_state()
        except TimeoutError as err:
            raise MixpadError(f"not finished after {INSTALL_TIMEOUT / 60:.0f} minutes (last step: {phase})") from err

    @property
    def _follows_beta(self) -> bool:
        """The device's own setting; firmware without it follows stable releases."""
        return self.client.config("system", "update_beta") == "true"

    async def async_update(self) -> None:
        self._beta = self._follows_beta
        self._token = self._entry.options.get(CONF_GITHUB_TOKEN, "")
        try:
            session = async_get_clientsession(self.hass)
            self._release = await async_fetch_latest_release(session, self._token, self._beta)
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
        if self._follows_beta != self._beta:
            # Forget the release seen under the other setting, so a beta is not left on offer once turned off.
            self._beta = self._follows_beta
            self._release = None
            self.async_schedule_update_ha_state(True)
        self.async_write_ha_state()
