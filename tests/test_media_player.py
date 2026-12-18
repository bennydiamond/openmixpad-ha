"""Tests for the OpenMixPad Home Assistant media_player entity."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.components.media_player import (
    ATTR_MEDIA_REPEAT,
    ATTR_MEDIA_SHUFFLE,
    ATTR_MEDIA_VOLUME_LEVEL,
    ATTR_MEDIA_VOLUME_MUTED,
    SERVICE_MEDIA_NEXT_TRACK,
    SERVICE_MEDIA_PAUSE,
    SERVICE_MEDIA_PLAY,
    SERVICE_MEDIA_PREVIOUS_TRACK,
    SERVICE_MEDIA_STOP,
    SERVICE_PLAY_MEDIA,
    SERVICE_REPEAT_SET,
    SERVICE_SHUFFLE_SET,
    SERVICE_VOLUME_DOWN,
    SERVICE_VOLUME_MUTE,
    SERVICE_VOLUME_SET,
    SERVICE_VOLUME_UP,
    BrowseMedia,
    MediaClass,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    RepeatMode,
)
from homeassistant.components.media_player import (
    DOMAIN as MEDIA_DOMAIN,
)
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .conftest import FakeDevice, settle


async def test_media_player_controls_and_state(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    device.state["media"] = {
        "state": "idle",
        "volume_level": 0.65,
        "is_volume_muted": False,
        "shuffle": True,
        "repeat": "all",
    }
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)

    reg = er.async_get(hass)
    entries = [e for e in reg.entities.values() if e.domain == MEDIA_DOMAIN]
    assert len(entries) == 1
    entity_id = entries[0].entity_id

    st = hass.states.get(entity_id)
    assert st is not None
    assert st.state == MediaPlayerState.IDLE
    assert st.attributes[ATTR_MEDIA_VOLUME_LEVEL] == 0.65
    assert st.attributes[ATTR_MEDIA_VOLUME_MUTED] is False
    assert st.attributes[ATTR_MEDIA_SHUFFLE] is True
    assert st.attributes[ATTR_MEDIA_REPEAT] == RepeatMode.ALL
    assert st.attributes["supported_features"] & MediaPlayerEntityFeature.BROWSE_MEDIA
    assert st.attributes["supported_features"] & MediaPlayerEntityFeature.SHUFFLE_SET
    assert st.attributes["supported_features"] & MediaPlayerEntityFeature.REPEAT_SET
    assert st.attributes["supported_features"] & MediaPlayerEntityFeature.NEXT_TRACK
    assert st.attributes["supported_features"] & MediaPlayerEntityFeature.PREVIOUS_TRACK

    await hass.services.async_call(
        MEDIA_DOMAIN, SERVICE_VOLUME_SET, {ATTR_ENTITY_ID: entity_id, ATTR_MEDIA_VOLUME_LEVEL: 0.4}, blocking=True
    )
    await hass.services.async_call(
        MEDIA_DOMAIN, SERVICE_VOLUME_MUTE, {ATTR_ENTITY_ID: entity_id, ATTR_MEDIA_VOLUME_MUTED: True}, blocking=True
    )
    await hass.services.async_call(MEDIA_DOMAIN, SERVICE_VOLUME_UP, {ATTR_ENTITY_ID: entity_id}, blocking=True)
    await hass.services.async_call(MEDIA_DOMAIN, SERVICE_VOLUME_DOWN, {ATTR_ENTITY_ID: entity_id}, blocking=True)
    await hass.services.async_call(
        MEDIA_DOMAIN,
        SERVICE_PLAY_MEDIA,
        {ATTR_ENTITY_ID: entity_id, "media_content_id": "http://127.0.0.1/tts.mp3", "media_content_type": "music"},
        blocking=True,
    )
    await hass.services.async_call(MEDIA_DOMAIN, SERVICE_MEDIA_PAUSE, {ATTR_ENTITY_ID: entity_id}, blocking=True)
    await hass.services.async_call(MEDIA_DOMAIN, SERVICE_MEDIA_PLAY, {ATTR_ENTITY_ID: entity_id}, blocking=True)
    await hass.services.async_call(MEDIA_DOMAIN, SERVICE_MEDIA_STOP, {ATTR_ENTITY_ID: entity_id}, blocking=True)
    await hass.services.async_call(
        MEDIA_DOMAIN, SERVICE_SHUFFLE_SET, {ATTR_ENTITY_ID: entity_id, ATTR_MEDIA_SHUFFLE: False}, blocking=True
    )
    await hass.services.async_call(
        MEDIA_DOMAIN, SERVICE_REPEAT_SET, {ATTR_ENTITY_ID: entity_id, ATTR_MEDIA_REPEAT: RepeatMode.ONE}, blocking=True
    )
    await hass.services.async_call(MEDIA_DOMAIN, SERVICE_MEDIA_NEXT_TRACK, {ATTR_ENTITY_ID: entity_id}, blocking=True)
    await hass.services.async_call(
        MEDIA_DOMAIN, SERVICE_MEDIA_PREVIOUS_TRACK, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )

    media_cmds = [c for c in device.commands if c.get("cmd") == "media"]
    assert [c["action"] for c in media_cmds] == [
        "volume_set",
        "volume_mute",
        "volume_up",
        "volume_down",
        "play_media",
        "pause",
        "resume",
        "stop",
        "shuffle_set",
        "repeat_set",
        "next_track",
        "previous_track",
    ]
    assert media_cmds[0]["volume_level"] == 0.4
    assert media_cmds[1]["is_volume_muted"] is True
    assert media_cmds[4]["media_content_id"] == "http://127.0.0.1/tts.mp3"
    assert media_cmds[8]["shuffle"] is False
    assert media_cmds[9]["repeat"] == "one"


async def test_media_player_browse_media(hass: HomeAssistant, device: FakeDevice, entry) -> None:
    from custom_components.openmixpad.media_player import MixpadMediaPlayer

    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)

    entity = MixpadMediaPlayer(entry.runtime_data)
    entity.hass = hass

    fake_tree = BrowseMedia(
        media_class=MediaClass.DIRECTORY,
        media_content_id="media-source://",
        media_content_type="",
        title="Media",
        can_play=False,
        can_expand=True,
    )
    with patch(
        "custom_components.openmixpad.media_player.media_source.async_browse_media",
        new=AsyncMock(return_value=fake_tree),
    ) as mock_browse:
        res = await entity.async_browse_media()

    assert res is fake_tree
    mock_browse.assert_awaited_once()
    content_filter = mock_browse.call_args.kwargs["content_filter"]
    assert content_filter(
        BrowseMedia(
            media_class=MediaClass.MUSIC,
            media_content_id="media-source://media_source/local/test.mp3",
            media_content_type="audio/mpeg",
            title="test.mp3",
            can_play=True,
            can_expand=False,
        )
    )
    assert not content_filter(
        BrowseMedia(
            media_class=MediaClass.IMAGE,
            media_content_id="media-source://media_source/local/photo.jpg",
            media_content_type="image/jpeg",
            title="photo.jpg",
            can_play=False,
            can_expand=False,
        )
    )

    reg = er.async_get(hass)
    entity_id = [e.entity_id for e in reg.entities.values() if e.domain == MEDIA_DOMAIN][0]
    await hass.services.async_call(
        MEDIA_DOMAIN,
        SERVICE_PLAY_MEDIA,
        {
            ATTR_ENTITY_ID: entity_id,
            "media_content_id": "http://127.0.0.1:8123/api/hls/abc/master_playlist.m3u8",
            "media_content_type": "application/vnd.apple.mpegurl",
        },
        blocking=True,
    )
    play_cmds = [c for c in device.commands if c.get("cmd") == "media" and c.get("action") == "play_media"]
    assert play_cmds[-1]["media_content_type"] == "application/vnd.apple.mpegurl"
    assert play_cmds[-1]["media_content_id"].endswith("/master_playlist.m3u8")
    assert "media_entity_id" not in play_cmds[-1]


async def test_media_player_play_media_forwards_camera_entity_id(
    hass: HomeAssistant, device: FakeDevice, entry
) -> None:
    hass.states.async_set("camera.front_door", "idle", {"friendly_name": "Front Door"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)

    reg = er.async_get(hass)
    entity_id = [e.entity_id for e in reg.entities.values() if e.domain == MEDIA_DOMAIN][0]

    class _Resolved:
        url = "/api/hls/token123/master_playlist.m3u8"
        mime_type = "application/vnd.apple.mpegurl"

    with patch(
        "homeassistant.components.media_source.async_resolve_media",
        new=AsyncMock(return_value=_Resolved()),
    ):
        await hass.services.async_call(
            MEDIA_DOMAIN,
            SERVICE_PLAY_MEDIA,
            {
                ATTR_ENTITY_ID: entity_id,
                "media_content_id": "media-source://camera/camera.front_door",
                "media_content_type": "application/vnd.apple.mpegurl",
            },
            blocking=True,
        )

    play_cmds = [c for c in device.commands if c.get("cmd") == "media" and c.get("action") == "play_media"]
    assert play_cmds[-1]["media_entity_id"] == "camera.front_door"
    assert play_cmds[-1]["media_title"] == "Front Door"
    assert "/api/hls/token123/master_playlist.m3u8" in play_cmds[-1]["media_content_id"]

    await hass.services.async_call(
        MEDIA_DOMAIN,
        SERVICE_PLAY_MEDIA,
        {
            ATTR_ENTITY_ID: entity_id,
            "media_content_id": "http://127.0.0.1:8123/api/camera_proxy_stream/camera.backyard?token=abc",
            "media_content_type": "video/mp4",
            "extra": {"title": "Backyard Feed"},
        },
        blocking=True,
    )
    play_cmds = [c for c in device.commands if c.get("cmd") == "media" and c.get("action") == "play_media"]
    assert play_cmds[-1]["media_entity_id"] == "camera.backyard"
    assert play_cmds[-1]["media_title"] == "Backyard Feed"
