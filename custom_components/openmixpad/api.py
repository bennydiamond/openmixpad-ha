"""Client for the MixPad D1 web API: one WebSocket (`/api/ws`) for state, push and commands."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import Any

import aiohttp

from .const import (
    COMMAND_TIMEOUT,
    HEARTBEAT_INTERVAL,
    HEARTBEAT_TIMEOUT,
    RECONNECT_MAX,
    RECONNECT_MIN,
)

_LOGGER = logging.getLogger(__name__)


class MixpadError(Exception):
    """The device could not be reached or refused a command."""


class MixpadAssociationError(MixpadError):
    """The device is associated with another Home Assistant."""


class MixpadAuthError(MixpadError):
    """The device wants credentials we do not have (HTTP 401)."""


async def async_get_info(
    session: aiohttp.ClientSession,
    host: str,
    port: int,
    headers: dict[str, str] | None,
) -> dict[str, Any]:
    """Fetch `GET /api/info`, the discovery manifest (device id, model, and the device's name)."""
    try:
        async with session.get(
            f"http://{host}:{port}/api/info",
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=8),
        ) as resp:
            if resp.status == 401:
                raise MixpadAuthError("credentials rejected")
            resp.raise_for_status()
            return await resp.json()
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise MixpadError(str(err)) from err


class MixpadClient:
    """Keeps a WebSocket to one device, mirrors its state and sends commands.

    The device is the server, so the integration is the one that reconnects. `connected` is the
    liveness signal Home Assistant entities use for availability.
    """

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        port: int,
        headers: dict[str, str] | None,
        instance_id: str = "",
        instance_name: str = "",
    ) -> None:
        self._session = session
        self.host = host
        self.port = port
        self._headers = headers
        # Which Home Assistant this is: the device keeps it as the association, and tells it apart from a browser.
        self._instance_id = instance_id
        self._instance_name = instance_name
        # Called when the user asks, in the device's web console, to remove the association; the integration then
        # deletes the device from Home Assistant, which tells the device back.
        self.on_dissociate_request: Callable[[], None] | None = None
        self.on_icon_request: Callable[[], None] | None = None
        self.on_entities_request: Callable[[], None] | None = None
        # The name of the Home Assistant that has the device, when it is not this one.
        self.association_conflict: str | None = None
        self._started = False
        self._background: set[asyncio.Task] = set()
        self.state: dict[str, Any] = {}
        self.connected = False
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._task: asyncio.Task | None = None
        self._pending: dict[int, asyncio.Future] = {}
        self._next_id = 0
        self._listeners: list[Callable[[], None]] = []
        self._button_listeners: list[Callable[[str, int], None]] = []
        self._first_state = asyncio.Event()

    # -- lifecycle ---------------------------------------------------------------------------

    async def async_start(self, timeout: float) -> None:
        """Connect and wait for the first full state, or raise MixpadError."""
        self._task = asyncio.create_task(self._run(), name=f"openmixpad {self.host}")
        try:
            async with asyncio.timeout(timeout):
                await self._first_state.wait()
            await self._ensure_association()
        except TimeoutError as err:
            await self.async_stop()
            raise MixpadError("no state received from the device") from err
        except MixpadError:
            await self.async_stop()
            raise
        self._started = True

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _ensure_association(self) -> None:
        """Make the device associated with this Home Assistant, or raise if it is with another one.

        An empty association is filled in: that is the first enrolment, and also a Home Assistant that still has the
        device taking it back after the user removed the association on the device while it was away.
        """
        link = self.state.get("config", {}).get("ha_link", {})
        current, current_name = link.get("instance_id", ""), link.get("instance_name", "")
        if not self._instance_id or (current == self._instance_id and current_name == self._instance_name):
            return
        if current and current != self._instance_id:
            raise MixpadAssociationError(current_name or current)
        try:
            await self.async_command(
                cmd="ha.associate", instance_id=self._instance_id, instance_name=self._instance_name
            )
        except MixpadError as err:
            if "unknown command" in str(err):
                return  # firmware from before associations existed
            if "another Home Assistant" in str(err):
                raise MixpadAssociationError(str(err)) from err
            raise

    async def _reassociate(self) -> None:
        """After a reconnect: the device may have lost the association meanwhile (removed on the device)."""
        try:
            await self._ensure_association()
            if self.association_conflict:
                self.association_conflict = None
                self._notify()
        except MixpadAssociationError as err:
            _LOGGER.error("MixPad %s is associated with another Home Assistant (%s)", self.host, err)
            self.association_conflict = str(err)
            self._notify()
        except MixpadError as err:
            _LOGGER.debug("MixPad %s: could not check the association: %s", self.host, err)

    async def async_stop(self) -> None:
        for background in list(self._background):
            background.cancel()
        task, self._task = self._task, None
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._set_connected(False)

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def add_button_listener(self, listener: Callable[[str, int], None]) -> Callable[[], None]:
        """Call listener(gesture, duration_ms) for every gesture the device reports, as it happens."""
        self._button_listeners.append(listener)
        return lambda: self._button_listeners.remove(listener)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    def _set_connected(self, connected: bool) -> None:
        if self.connected != connected:
            self.connected = connected
            self._notify()

    # -- connection loop ---------------------------------------------------------------------

    async def _run(self) -> None:
        delay = RECONNECT_MIN
        while True:
            try:
                async with self._session.ws_connect(
                    f"ws://{self.host}:{self.port}/api/ws", headers=self._headers, heartbeat=None
                ) as ws:
                    self._ws = ws
                    delay = RECONNECT_MIN
                    if self._instance_id:
                        # Tell the device this connection is Home Assistant (it is what turns its pill green).
                        await ws.send_json({"cmd": "ha.hello", "instance_id": self._instance_id})
                    await self._serve(ws)
            except (aiohttp.ClientError, TimeoutError, OSError) as err:
                _LOGGER.debug("MixPad %s: %s", self.host, err)
            finally:
                self._ws = None
                self._set_connected(False)
                self._fail_pending()
            await asyncio.sleep(delay)
            delay = min(delay * 2, RECONNECT_MAX)

    async def _serve(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        heartbeat = asyncio.create_task(self._heartbeat(ws))
        try:
            while True:
                msg = await ws.receive(timeout=HEARTBEAT_TIMEOUT)
                if msg.type is aiohttp.WSMsgType.TEXT:
                    self._handle(msg.json())
                elif msg.type in (
                    aiohttp.WSMsgType.CLOSE,
                    aiohttp.WSMsgType.CLOSING,
                    aiohttp.WSMsgType.CLOSED,
                    aiohttp.WSMsgType.ERROR,
                ):
                    return
        finally:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat

    async def _heartbeat(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        # The device answers with a result frame, which also resets the receive timeout.
        while True:
            await asyncio.sleep(HEARTBEAT_INTERVAL)
            await ws.send_json({"cmd": "ping"})

    # -- incoming frames ---------------------------------------------------------------------

    def _handle(self, msg: dict[str, Any]) -> None:
        kind, data = msg.get("type"), msg.get("data")
        if kind == "result":
            fut = self._pending.pop(msg.get("id"), None)
            if fut and not fut.done():
                if msg.get("ok"):
                    fut.set_result(msg.get("result"))
                else:
                    fut.set_exception(MixpadError(msg.get("error", "command failed")))
            return
        if kind == "ha_dissociate":
            # The user pressed "Remove association" in the device's web console.
            if self.on_dissociate_request:
                self.on_dissociate_request()
            return
        if kind == "ha_request_icon":
            # The user pressed "Request icon" in the device's web console.
            if self.on_icon_request:
                self.on_icon_request()
            return
        if kind == "ha_request_entities":
            # The user clicked Refresh in the UI widget entity picker.
            if self.on_entities_request:
                self.on_entities_request()
            return
        if not isinstance(data, dict):
            return
        if kind == "state":
            self.state = data
            self._first_state.set()
            if self._started:  # a reconnect: the association may have changed while the device was away
                self._spawn(self._reassociate())
        elif kind == "sensors":
            self.state["sensors"] = data
            # The sensors frame carries the dimmer, display and button maps too.
            for key in ("dimmer", "display", "button"):
                if key in data:
                    self.state[key] = data[key]
        elif kind in ("dimmer", "display", "button", "media"):
            self.state.setdefault(kind, {}).update(data)
            if kind == "button" and (gesture := data.get("last_gesture")):
                # Only `button` frames are gestures as they happen; the `state` and `sensors` frames repeat
                # the last one and must never fire again.
                for listener in list(self._button_listeners):
                    listener(gesture, int(data.get("last_duration_ms") or 0))
        elif kind == "config":
            ns, settings = data.get("namespace"), data.get("settings")
            if ns and isinstance(settings, dict):
                self.state.setdefault("config", {}).setdefault(ns, {}).update(settings)
        else:
            return
        self._set_connected(True)
        self._notify()

    # -- commands ----------------------------------------------------------------------------

    def _fail_pending(self) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(MixpadError("connection lost"))
        self._pending.clear()

    async def async_command(self, **cmd: Any) -> Any:
        """Send one RPC command and return its result."""
        ws = self._ws
        if ws is None or not self.connected:
            raise MixpadError("device not connected")
        self._next_id += 1
        cmd_id = self._next_id
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[cmd_id] = fut
        try:
            await ws.send_json({"id": cmd_id, **cmd})
            async with asyncio.timeout(COMMAND_TIMEOUT):
                return await fut
        except TimeoutError as err:
            raise MixpadError("command timed out") from err
        finally:
            self._pending.pop(cmd_id, None)

    async def async_set_config(self, namespace: str, **settings: str) -> None:
        await self.async_command(cmd="config.set", namespace=namespace, settings=settings)

    async def async_push_entities(self, entities: list[dict[str, Any]]) -> None:
        await self.async_command(cmd="ha.entities", entities=entities)

    async def async_push_entity_states(self, entities: list[dict[str, Any]]) -> None:
        await self.async_command(cmd="ha.entity_states", entities=entities)

    async def async_media(self, **params: Any) -> Any:
        return await self.async_command(cmd="media", **params)

    def config(self, namespace: str, key: str) -> str | None:
        return self.state.get("config", {}).get(namespace, {}).get(key)
