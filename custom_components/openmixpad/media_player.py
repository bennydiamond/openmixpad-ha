"""Media player entity for the OpenMixPad speaker (volume, mute, and parallel audio playback)."""

from __future__ import annotations

from typing import Any

from homeassistant.components import media_source
from homeassistant.components.media_player import (
    BrowseMedia,
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
    async_process_play_media_url,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import MixpadConfigEntry
from .api import MixpadClient
from .entity import MixpadEntity

_SUPPORTED_FEATURES = (
    MediaPlayerEntityFeature.BROWSE_MEDIA
    | MediaPlayerEntityFeature.PLAY_MEDIA
    | MediaPlayerEntityFeature.STOP
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.VOLUME_SET
    | MediaPlayerEntityFeature.VOLUME_MUTE
    | MediaPlayerEntityFeature.VOLUME_STEP
)


async def async_setup_entry(
    hass: HomeAssistant, entry: MixpadConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([MixpadMediaPlayer(entry.runtime_data)])


class MixpadMediaPlayer(MixpadEntity, MediaPlayerEntity):
    """The MixPad D1 built-in speaker exposed as a Home Assistant media_player."""

    _attr_device_class = MediaPlayerDeviceClass.SPEAKER
    _attr_supported_features = _SUPPORTED_FEATURES
    _attr_translation_key = "speaker"
    _attr_name = "Speaker"

    def __init__(self, client: MixpadClient) -> None:
        super().__init__(client, "speaker")

    def _media(self) -> dict[str, Any]:
        val = self.client.state.get("media")
        return val if isinstance(val, dict) else {}

    @property
    def state(self) -> MediaPlayerState:
        raw = str(self._media().get("state") or "idle").lower()
        if raw == "playing":
            return MediaPlayerState.PLAYING
        if raw == "paused":
            return MediaPlayerState.PAUSED
        return MediaPlayerState.IDLE

    @property
    def volume_level(self) -> float | None:
        val = self._media().get("volume_level")
        if isinstance(val, (int, float)):
            return max(0.0, min(1.0, float(val)))
        return None

    @property
    def is_volume_muted(self) -> bool | None:
        val = self._media().get("is_volume_muted")
        if isinstance(val, bool):
            return val
        return None

    @property
    def media_content_id(self) -> str | None:
        val = self._media().get("media_content_id")
        return str(val) if val else None

    @property
    def media_content_type(self) -> MediaType | str | None:
        val = self._media().get("media_content_type")
        return str(val) if val else None

    @property
    def media_title(self) -> str | None:
        val = self._media().get("media_title")
        return str(val) if val else None

    async def async_set_volume_level(self, volume: float) -> None:
        await self.client.async_media(action="volume_set", volume_level=max(0.0, min(1.0, float(volume))))

    async def async_mute_volume(self, mute: bool) -> None:
        await self.client.async_media(action="volume_mute", is_volume_muted=bool(mute))

    async def async_volume_up(self) -> None:
        await self.client.async_media(action="volume_up")

    async def async_volume_down(self) -> None:
        await self.client.async_media(action="volume_down")

    async def async_media_stop(self) -> None:
        await self.client.async_media(action="stop")

    async def async_media_pause(self) -> None:
        await self.client.async_media(action="pause")

    async def async_media_play(self) -> None:
        await self.client.async_media(action="resume")

    async def async_browse_media(
        self,
        media_content_type: MediaType | str | None = None,
        media_content_id: str | None = None,
    ) -> BrowseMedia:
        """Implement the websocket media browsing helper."""
        return await media_source.async_browse_media(
            self.hass,
            media_content_id,
            content_filter=lambda item: (
                item.media_content_type.startswith("audio/")
                or item.media_content_type.startswith("video/")
                or "mpegurl" in item.media_content_type
            ),
        )

    async def async_play_media(self, media_type: MediaType | str, media_id: str, **kwargs: Any) -> None:
        url = media_id
        if media_source.is_media_source_id(media_id):
            resolved = await media_source.async_resolve_media(self.hass, media_id, self.entity_id)
            url = resolved.url
        url = async_process_play_media_url(self.hass, url)
        extra = kwargs.get("extra") or {}
        title = str(extra.get("title") or "") if isinstance(extra, dict) else ""
        await self.client.async_media(
            action="play_media",
            media_content_id=url,
            media_content_type=str(media_type),
            media_title=title,
        )
