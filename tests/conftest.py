"""A fake MixPad D1: the same `/api/info` and `/api/ws` contract as mixpad_webd, with a script's worth of state."""

from __future__ import annotations

import asyncio
import copy
import secrets
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

import pytest
from aiohttp import BasicAuth, WSMsgType, web
from aiohttp.test_utils import TestServer
from homeassistant.const import CONF_HOST, CONF_PORT
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components import openmixpad as integration
from custom_components.openmixpad import api, config_flow, const, update

DEVICE_ID = "mixpad_d1_84c8a08ae596"

STATE: dict[str, Any] = {
    "device_id": DEVICE_ID,
    "hostname": "mixpad-d1",
    "model": "MixPad D1",
    "manufacturer": "Orvibo",
    "sw_version": "2026.11.16h",
    "dimmer": {
        "state": "ON",
        "powered": True,
        "brightness": 75,
        "brightness_255": 191,
        "mode": "dimmer",
        "curve": "logarithmic",
    },
    "display": {"state": "ON", "brightness": 204, "brightness_pct": 80},
    "button": {"pressed": False, "last_gesture": "none"},
    "sensors": {
        "power_meter": {
            "voltage_v": 118,
            "active_power_w": 42,
            "estimated_current_a": 0.356,
            "energy_today_kwh": 0.142,
            "energy_total_kwh": 12.45,
            "conduction_pct": 75.0,
            "relay_closed": True,
            "fault_active": False,
        },
        "ambient_light": {"illuminance_lux": 37.8},
        "thermal": {"soc_temp_c": 49.6},
        "system": {
            "wifi_rssi_dbm": -53,
            "mem_avail_mb": 256,
            "disk_avail_mb": 1024,
            "cpu_usage_pct": 12.5,
            "load_avg_1m": 0.42,
            "load_avg_5m": 0.35,
            "load_avg_15m": 0.28,
        },
        "mic_hardware_muted": False,
    },
    "config": {
        "dimmer": {
            "fade_on_ms": "200",
            "fade_out_ms": "300",
            "min_on": "10",
            "double_press_brightness": "100",
            "power_on": "restore",
            "curve": "logarithmic",
        },
        "button": {"click_timeout_ms": "300", "hold_threshold_ms": "400"},
        "display": {
            "auto_brightness": "true",
            "night_mode_enabled": "false",
            "night_start": "22:00",
            "night_end": "07:00",
            "night_brightness": "20",
            "night_screen_off": "false",
            "night_sleep_timeout_sec": "10",
            "night_wake_on_button": "true",
            "auto_home_enabled": "false",
            "auto_home_timeout_sec": "30",
            "lcd_deghoster": "false",
        },
    },
}


class FakeDevice:
    """Serves the two endpoints the integration uses and records every command it receives."""

    def __init__(self, device_id: str = DEVICE_ID, name: str = "Kitchen") -> None:
        self.state = copy.deepcopy(STATE)
        self.state["device_id"] = device_id
        self.state["device_name"] = name
        self.commands: list[dict[str, Any]] = []
        self.sockets: list[web.WebSocketResponse] = []
        self.password: str | None = None
        self.setup_mode = False  # Wi-Fi setup or password recovery: everybody is let in, password or not
        self.lose_password_answer = False  # take the next new password, then drop the connection
        self.silent = False  # when True, stop answering (simulates a dead link)
        # The Home Assistant association, as the real device keeps it (config namespace ha_link).
        self.association: dict[str, str] | None = None
        self.ha_token: str | None = None  # given once, when the association is made
        self.logins: list[str] = []  # the passwords that were tried
        self.hellos: list[str] = []  # the instance ids that said ha.hello
        self.ha_streams: list[dict[str, Any]] = []  # the ha.stream answers to a camera card being tapped
        self.ha_notifies: list[dict[str, Any]] = []
        self.ha_notify_clears: list[dict[str, Any]] = []
        self.ha_entities_pushes: list[list[dict[str, Any]]] = []
        self.dissociate_calls: list[dict[str, Any]] = []  # POST /api/ha/dissociate bodies
        self.ha_support = True  # False: firmware from before associations existed
        self.dissociate_status = 200
        # The updater: what was asked of it, and the status it answers with, one per request (the last one stays).
        self.update_calls: list[tuple[str, dict[str, Any]]] = []
        self.update_statuses: list[dict[str, Any]] = [{"phase": "idle"}]
        self.update_refusal = ""  # a reason: the check of the release is refused with it
        self.server: TestServer | None = None

    def _authorised(self, request: web.Request) -> bool:
        if self.password is None or self.setup_mode:
            return True
        if self.ha_token and request.headers.get("Authorization") == f"Bearer {self.ha_token}":
            return True
        try:
            auth = BasicAuth.decode(request.headers["Authorization"], encoding="utf-8")
        except KeyError, ValueError:
            return False
        self.logins.append(auth.password)
        return auth.password == self.password

    async def info(self, request: web.Request) -> web.Response:
        if not self._authorised(request):
            return web.Response(status=401)
        link = self.association or {}
        return web.json_response(
            {
                "device_id": self.state["device_id"],
                "device_name": self.state["device_name"],
                "model": "MixPad D1",
                "manufacturer": "Orvibo",
                "ha_instance_id": link.get("instance_id", ""),
                "ha_instance_name": link.get("instance_name", ""),
            }
        )

    async def auth_status(self, request: web.Request) -> web.Response:
        return web.json_response({"password_set": self.password is not None})

    async def auth_password(self, request: web.Request) -> web.Response:
        if not self._authorised(request):  # like the rest of the API, before the current password is looked at
            return web.Response(status=401)
        body = await request.json()
        if self.password is not None and body.get("current_password") != self.password:
            return web.json_response({"error": "current password is incorrect"}, status=401)
        self.password = body["password"] or None
        if self.lose_password_answer:
            self.lose_password_answer = False
            request.transport.close()
        return web.json_response({"ok": True})

    async def update_post(self, request: web.Request) -> web.Response:
        if not self._authorised(request):
            return web.Response(status=401)
        self.update_calls.append((request.path, await request.json()))
        if self.update_refusal:
            return web.json_response({"error": self.update_refusal}, status=400)
        return web.json_response({"ok": True})

    async def update_status(self, request: web.Request) -> web.Response:
        status = self.update_statuses.pop(0) if len(self.update_statuses) > 1 else self.update_statuses[0]
        # "sw_version" in a scripted status: the device now runs that version and says so.
        if version := status.get("sw_version"):
            self.state["sw_version"] = version
            await self.push("state", self.state)
        return web.json_response(status)

    def _sync_link(self) -> None:
        link = self.association or {}
        self.state["config"]["ha_link"] = {
            "instance_id": link.get("instance_id", ""),
            "instance_name": link.get("instance_name", ""),
        }

    async def dissociate(self, request: web.Request) -> web.Response:
        """POST /api/ha/dissociate: Home Assistant says it removed the device."""
        body = await request.json()
        self.dissociate_calls.append(body)
        if self.dissociate_status != 200:
            return web.json_response({"error": "refused"}, status=self.dissociate_status)
        if self.association and body.get("instance_id") == self.association["instance_id"]:
            self.association = self.ha_token = None
            self._sync_link()
        return web.json_response({"ok": True})

    def _ha_command(self, cmd: dict[str, Any]) -> dict[str, Any]:
        if not self.ha_support:
            return {"type": "result", "id": cmd.get("id"), "ok": False, "error": f'unknown command "{cmd["cmd"]}"'}
        if cmd["cmd"] == "ha.hello":
            self.hellos.append(cmd["instance_id"])
        elif cmd["cmd"] == "ha.associate":
            current = self.association
            if current and current["instance_id"] != cmd["instance_id"]:
                who = current["instance_name"] or current["instance_id"]
                err = f"this device is associated with another Home Assistant ({who})"
                return {"type": "result", "id": cmd.get("id"), "ok": False, "error": err}
            self.association = {"instance_id": cmd["instance_id"], "instance_name": cmd.get("instance_name", "")}
            self._sync_link()
            if self.ha_token is None:
                self.ha_token = secrets.token_hex(8)
                result = {"ha_token": self.ha_token}
                return {"type": "result", "id": cmd.get("id"), "ok": True, "result": result}
        elif cmd["cmd"] == "ha.entities":
            self.ha_entities_pushes.append(list(cmd.get("entities", [])))
        elif cmd["cmd"] == "ha.stream":
            self.ha_streams.append(cmd)
        elif cmd["cmd"] == "ha.notify":
            self.ha_notifies.append(cmd)
        elif cmd["cmd"] == "ha.notify_clear":
            self.ha_notify_clears.append(cmd)
        return {"type": "result", "id": cmd.get("id"), "ok": True, "result": {}}

    async def start(self) -> FakeDevice:
        app = web.Application()
        app.router.add_get("/api/info", self.info)
        app.router.add_get("/api/auth/status", self.auth_status)
        app.router.add_post("/api/auth/password", self.auth_password)
        app.router.add_get("/api/ws", self.ws)
        app.router.add_post("/api/ha/dissociate", self.dissociate)
        app.router.add_post("/api/update/upload", self.update_upload)
        app.router.add_post("/api/update/install", self.update_post)
        app.router.add_get("/api/update/status", self.update_status)
        self.server = TestServer(app, host="127.0.0.1")
        await self.server.start_server()
        return self

    async def stop(self) -> None:
        await self.drop()
        await self.server.close()

    async def ws(self, request: web.Request) -> web.StreamResponse:
        if not self._authorised(request):
            return web.Response(status=401)
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.sockets.append(ws)
        self._sync_link()
        await ws.send_json({"type": "state", "data": self.state})
        async for msg in ws:
            if msg.type is not WSMsgType.TEXT or self.silent:
                continue
            cmd = msg.json()
            if str(cmd.get("cmd", "")).startswith("ha."):
                await ws.send_json(self._ha_command(cmd))
                continue
            if cmd.get("cmd") != "ping":
                self.commands.append(cmd)
            await ws.send_json({"type": "result", "id": cmd.get("id"), "ok": True, "result": {}})
        return ws

    async def push(self, frame_type: str, data: Any) -> None:
        # A client that reloaded has closed its old socket; only the open ones get the frame.
        self.sockets = [ws for ws in self.sockets if not ws.closed]
        for ws in self.sockets:
            await ws.send_json({"type": frame_type, "data": data})

    async def update_upload(self, request: web.Request) -> web.Response:
        if not self._authorised(request):
            return web.Response(status=401)
        if self.update_refusal:
            return web.json_response({"error": self.update_refusal}, status=400)
        package = (await request.post())["package"].file.read()
        self.update_calls.append(("/api/update/upload", package.decode()))
        return web.json_response({"available": True})

    async def drop(self) -> None:
        for ws in self.sockets:
            await ws.close()
        self.sockets.clear()


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def allow_localhost_sockets(socket_enabled):
    """The fake device is a real server on 127.0.0.1, which the harness blocks by default."""
    yield


@pytest.fixture(autouse=True)
def plain_http_device(monkeypatch):
    """The fake device speaks plain HTTP, which the config flow refuses from a real one."""

    async def no_certificate(host: str, port: int) -> str:
        return ""

    monkeypatch.setattr(config_flow, "async_fetch_cert_sha256", no_certificate)


@pytest.fixture(autouse=True)
def fast_timers(monkeypatch):
    """Reconnect, heartbeat and command timeouts in tenths of a second, so tests do not wait."""
    for name, value in (
        ("RECONNECT_MIN", 0.05),
        ("RECONNECT_MAX", 0.1),
        ("HEARTBEAT_INTERVAL", 0.2),
        ("HEARTBEAT_TIMEOUT", 0.6),
        ("COMMAND_TIMEOUT", 0.5),
    ):
        monkeypatch.setattr(api, name, value)
    monkeypatch.setattr(update, "INSTALL_POLL", 0.05)
    monkeypatch.setattr(integration, "FIRST_STATE_TIMEOUT", 0.5)


class FakeGitHub:
    """Stands in for the firmware's latest release."""

    def __init__(self) -> None:
        self.version = "2026.11.0"
        self.published = datetime(2026, 11, 1, tzinfo=UTC)
        self.error: Exception | None = None
        self.installable = True
        self.tokens: list[str] = []
        self.beta_version: str | None = None
        self.download_error: Exception | None = None

    async def fetch(self, session, token: str, beta: bool = False) -> update.Release:
        self.tokens.append(token)
        version = self.beta_version if beta and self.beta_version else self.version
        if self.error:
            raise self.error
        url = f"https://github.com/{const.FIRMWARE_REPOSITORY}/releases/tag/{version}"
        manifest = self.manifest_url(version) if self.installable else ""
        return update.Release(version, url, "What changed", self.published, manifest)

    async def download(self, session, manifest_url: str) -> bytes:
        if self.download_error:
            raise self.download_error
        return f"package of {manifest_url}".encode()

    def manifest_url(self, version: str) -> str:
        return f"https://github.com/{const.FIRMWARE_REPOSITORY}/releases/download/{version}/{version}.json"


@pytest.fixture(autouse=True)
def github(monkeypatch) -> FakeGitHub:
    """No test reaches GitHub."""
    fake = FakeGitHub()
    monkeypatch.setattr(update, "async_fetch_latest_release", fake.fetch)
    monkeypatch.setattr(update, "async_download_package", fake.download)
    return fake


@pytest.fixture
async def device() -> AsyncGenerator[FakeDevice]:
    dev = await FakeDevice().start()
    yield dev
    await dev.stop()


@pytest.fixture
def entry(device: FakeDevice) -> MockConfigEntry:
    return MockConfigEntry(
        domain=const.DOMAIN,
        title="MixPad D1",
        unique_id=DEVICE_ID,
        data={CONF_HOST: "127.0.0.1", CONF_PORT: device.server.port},
    )


async def settle(hass) -> None:
    await hass.async_block_till_done()
    await asyncio.sleep(0.05)
    await hass.async_block_till_done()
