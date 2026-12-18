"""Media player entity for the OpenMixPad speaker (volume, mute, and parallel audio playback)."""

from __future__ import annotations

import re
from typing import Any

from homeassistant.components import media_source
from homeassistant.components.media_player import (
    BrowseMedia,
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
    RepeatMode,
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
    | MediaPlayerEntityFeature.SHUFFLE_SET
    | MediaPlayerEntityFeature.REPEAT_SET
    | MediaPlayerEntityFeature.NEXT_TRACK
    | MediaPlayerEntityFeature.PREVIOUS_TRACK
)


_CAMERA_ENTITY_RE = re.compile(r"(camera\.[a-zA-Z0-9_]+)")
_MEDIA_SOURCE_CAMERA_RE = re.compile(r"^media-source://camera/([a-zA-Z0-9_.]+)")


def _extract_media_entity_id(
    media_id: str,
    resolved_url: str,
    extra: Any,
    meta: dict[str, Any],
) -> str:
    """Best-effort camera/media_player entity_id extraction for play_media."""
    for container in (extra if isinstance(extra, dict) else {}, meta):
        for key in ("media_entity_id", "entity_id"):
            val = container.get(key)
            if isinstance(val, str):
                candidate = val.strip().lower()
                if candidate.startswith(("camera.", "media_player.")):
                    return candidate

    for raw in (media_id, resolved_url):
        text = raw.strip()
        if not text:
            continue
        m_src = _MEDIA_SOURCE_CAMERA_RE.match(text)
        if m_src:
            obj = m_src.group(1).lower()
            return obj if obj.startswith("camera.") else f"camera.{obj}"
        m_cam = _CAMERA_ENTITY_RE.search(text)
        if m_cam:
            return m_cam.group(1).lower()
    return ""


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

    @property
    def media_artist(self) -> str | None:
        val = self._media().get("media_artist")
        return str(val) if val else None

    @property
    def media_album_name(self) -> str | None:
        val = self._media().get("media_album_name")
        return str(val) if val else None

    @property
    def shuffle(self) -> bool | None:
        media = self._media()
        if not media:
            return None
        val = media.get("shuffle")
        if isinstance(val, bool):
            return val
        return False

    @property
    def repeat(self) -> RepeatMode | str | None:
        media = self._media()
        if not media:
            return None
        raw = str(media.get("repeat") or "off").lower()
        if raw == "all":
            return RepeatMode.ALL
        if raw == "one":
            return RepeatMode.ONE
        return RepeatMode.OFF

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

    async def async_set_shuffle(self, shuffle: bool) -> None:
        await self.client.async_media(action="shuffle_set", shuffle=bool(shuffle))

    async def async_set_repeat(self, repeat: RepeatMode) -> None:
        await self.client.async_media(action="repeat_set", repeat=str(repeat))

    async def async_media_next_track(self) -> None:
        await self.client.async_media(action="next_track")

    async def async_media_previous_track(self) -> None:
        await self.client.async_media(action="previous_track")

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
        meta = extra.get("metadata") if isinstance(extra, dict) else None
        meta = meta if isinstance(meta, dict) else {}
        media_entity_id = _extract_media_entity_id(media_id, url, extra, meta)
        title = str((extra.get("title") if isinstance(extra, dict) else None) or meta.get("title") or "")
        if not title and media_entity_id:
            st = self.hass.states.get(media_entity_id)
            if st is not None:
                title = st.name
        artist = str((extra.get("artist") if isinstance(extra, dict) else None) or meta.get("artist") or "")
        album = str(
            (extra.get("album") if isinstance(extra, dict) else None)
            or meta.get("albumName")
            or meta.get("album")
            or ""
        )
        payload: dict[str, Any] = {
            "action": "play_media",
            "media_content_id": url,
            "media_content_type": str(media_type),
            "media_title": title,
            "media_artist": artist,
            "media_album_name": album,
        }
        if media_entity_id:
            payload["media_entity_id"] = media_entity_id
        await self.client.async_media(**payload)
