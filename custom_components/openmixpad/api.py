"""Client for the MixPad D1 web API: one WebSocket (`/api/ws`) for state, push and commands."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import ssl
from collections.abc import Callable
from typing import Any

import aiohttp

from .action_limiter import ActionLimiter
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


class MixpadInsecureError(MixpadError):
    """The device did not answer with TLS, so nothing may be sent to it."""


class MixpadAssociationError(MixpadError):
    """The device is associated with another Home Assistant."""


class MixpadAuthError(MixpadError):
    """The device wants credentials we do not have (HTTP 401)."""


def ssl_for_fingerprint(cert_sha256: str) -> aiohttp.Fingerprint | bool:
    """Return an aiohttp Fingerprint verifier when a SHA-256 hex digest is configured."""
    fp = cert_sha256.strip().lower()
    if not fp:
        return True
    return aiohttp.Fingerprint(bytes.fromhex(fp))


async def async_fetch_cert_sha256(host: str, port: int) -> str:
    """Perform a TLS handshake to fetch the device certificate's SHA-256 fingerprint (TOFU).

    Raises MixpadInsecureError when TLS fails: falling back to HTTP would send the console password in clear to
    whoever answers at that address.
    """
    # Not ssl.create_default_context(): it reads the CA store from disk, which blocks the event loop.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port, ssl=ctx), timeout=5.0)
    except ssl.SSLError as err:
        raise MixpadInsecureError(str(err)) from err
    except (OSError, TimeoutError) as err:
        raise MixpadError(str(err)) from err
    try:
        ssl_obj = writer.get_extra_info("ssl_object")
        der = ssl_obj.getpeercert(binary_form=True) if ssl_obj is not None else None
        if not der:
            raise MixpadInsecureError("no certificate")
        return hashlib.sha256(der).hexdigest()
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


async def async_get_info(
    session: aiohttp.ClientSession,
    host: str,
    port: int,
    headers: dict[str, str] | None,
    cert_sha256: str = "",
) -> dict[str, Any]:
    """Fetch `GET /api/info`, the discovery manifest (device id, model, and the device's name)."""
    scheme = "https" if cert_sha256 else "http"
    try:
        async with session.get(
            f"{scheme}://{host}:{port}/api/info",
            headers=headers,
            ssl=ssl_for_fingerprint(cert_sha256),
            timeout=aiohttp.ClientTimeout(total=8),
        ) as resp:
            if resp.status == 401:
                raise MixpadAuthError("credentials rejected")
            resp.raise_for_status()
            return await resp.json()
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise MixpadError(str(err)) from err


async def async_get_password_set(session: aiohttp.ClientSession, host: str, port: int, cert_sha256: str = "") -> bool:
    """Whether the device's web console has a password.

    An answer to `/api/info` without credentials does not tell: a device in Wi-Fi setup or password recovery lets
    everybody in.
    """
    scheme = "https" if cert_sha256 else "http"
    try:
        async with session.get(
            f"{scheme}://{host}:{port}/api/auth/status",
            ssl=ssl_for_fingerprint(cert_sha256),
            timeout=aiohttp.ClientTimeout(total=8),
        ) as resp:
            resp.raise_for_status()
            return bool((await resp.json())["password_set"])
    except (aiohttp.ClientError, TimeoutError, ValueError, KeyError) as err:
        raise MixpadError(str(err)) from err


async def async_set_password(
    session: aiohttp.ClientSession, host: str, port: int, password: str, cert_sha256: str = ""
) -> None:
    """Give a password to the web console of a device that has none."""
    scheme = "https" if cert_sha256 else "http"
    try:
        async with session.post(
            f"{scheme}://{host}:{port}/api/auth/password",
            # The login and the current password are ignored while there is none. They let a retry succeed when the
            # device took the password but its answer was lost.
            headers={"Authorization": aiohttp.encode_basic_auth("", password)},
            json={"password": password, "current_password": password},
            ssl=ssl_for_fingerprint(cert_sha256),
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status == 401:
                raise MixpadAuthError("the device already has another password")
            resp.raise_for_status()
    except (aiohttp.ClientError, TimeoutError) as err:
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
        cert_sha256: str = "",
        ha_token: str = "",
        ha_port: int = 0,
        ha_ssl: bool = False,
    ) -> None:
        self._session = session
        self.host = host
        self.port = port
        self._headers = dict(headers) if headers else {}
        self._cert_sha256 = cert_sha256.strip().lower()
        self._ha_token = ha_token.strip()
        self._token_refused = False
        self._password_refused = False
        # The device refuses every credential we have; on_auth_failed is called when that happens after the start.
        self.auth_failed = False
        self.on_auth_failed: Callable[[], None] | None = None
        # Which Home Assistant this is: the device keeps it as the association, and tells it apart from a browser.
        self._instance_id = instance_id
        self._instance_name = instance_name
        # Where this Home Assistant's own web server listens, so the device can fetch pictures (/local/..., an
        # uploaded person picture) from the address it sees this connection come from.
        self._ha_port = ha_port
        self._ha_ssl = ha_ssl
        # Called when the user asks, in the device's web console, to remove the association; the integration then
        # deletes the device from Home Assistant, which tells the device back.
        self.on_dissociate_request: Callable[[], None] | None = None
        self.on_icon_request: Callable[[], None] | None = None
        self.on_entities_request: Callable[[], None] | None = None
        # Called with a camera's entity id when the device asks for the address of its stream (a card was tapped).
        self.on_stream_request: Callable[[str], None] | None = None
        # Called with an action payload dict when an interactive widget sends ha_action.
        self.on_action_request: Callable[[dict[str, Any]], None] | None = None
        self.on_notification_action: Callable[[dict[str, Any]], None] | None = None
        self._notification_listeners: list[Callable[[dict[str, Any]], None]] = []
        # The buttons of the notifications can start automations. All of them count together: the device chooses the
        # tags and names it sends. It waits for no answer, so one that is refused is only dropped.
        self._notification_limiter = ActionLimiter(self._on_notification, lambda _data: None, lambda _data: None)
        self.on_token_received: Callable[[str], None] | None = None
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

    @property
    def web_url(self) -> str:
        """The address of the device's web console: HTTPS when the device has a certificate."""
        scheme = "https" if self._cert_sha256 else "http"
        return f"{scheme}://{self.host}:{self.port}"

    async def async_request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        """Call the device's web API; a refusal raises MixpadError with the device's own reason."""
        try:
            async with self._session.request(
                method,
                f"{self.web_url}{path}",
                json=body,
                headers=self._request_headers(),
                ssl=ssl_for_fingerprint(self._cert_sha256),
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                data = await resp.json(content_type=None)
                if resp.status >= 400:
                    raise MixpadError((data or {}).get("error") or f"HTTP {resp.status}")
                return data or {}
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise MixpadError(str(err) or type(err).__name__) from err

    async def async_upload_package(self, package: bytes) -> dict[str, Any]:
        """Hand the device an update package; it verifies and stages it, and installs nothing yet."""
        form = aiohttp.FormData()
        form.add_field("package", package, filename="mixpad-update.tar.gz", content_type="application/gzip")
        try:
            async with self._session.post(
                f"{self.web_url}/api/update/upload",
                data=form,
                headers=self._request_headers(),
                ssl=ssl_for_fingerprint(self._cert_sha256),
                timeout=aiohttp.ClientTimeout(total=600),
            ) as resp:
                data = await resp.json(content_type=None)
                if resp.status >= 400:
                    raise MixpadError((data or {}).get("error") or f"HTTP {resp.status}")
                return data or {}
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise MixpadError(str(err) or type(err).__name__) from err

    # -- lifecycle ---------------------------------------------------------------------------

    async def async_start(self, timeout: float) -> None:
        """Connect and wait for the first full state, or raise MixpadError."""
        self._task = asyncio.create_task(self._run(), name=f"openmixpad {self.host}")
        try:
            async with asyncio.timeout(timeout):
                await self._first_state.wait()
            if self.auth_failed:
                raise MixpadAuthError("the device refused the association token and the password")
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
            res = await self.async_command(
                cmd="ha.associate", instance_id=self._instance_id, instance_name=self._instance_name
            )
            if isinstance(res, dict) and (tok := str(res.get("ha_token") or "").strip()):
                self._ha_token = tok
                self._token_refused = False
                if self.on_token_received:
                    self.on_token_received(tok)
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
        self._notification_limiter.stop()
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

    def add_notification_listener(self, listener: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        """Call listener(payload) for every notification action or dismissal."""
        self._notification_listeners.append(listener)
        return lambda: self._notification_listeners.remove(listener)

    def _on_notification(self, data: dict[str, Any]) -> None:
        if self.on_notification_action:
            self.on_notification_action(data)
        for listener in list(self._notification_listeners):
            listener(data)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    def _set_connected(self, connected: bool) -> None:
        if self.connected != connected:
            self.connected = connected
            self._notify()

    # -- connection loop ---------------------------------------------------------------------

    def _request_headers(self) -> dict[str, str] | None:
        if self._ha_token and not self._token_refused:
            return {"Authorization": f"Bearer {self._ha_token}"}
        return None if self._password_refused else self._headers or None

    def _credentials_refused(self) -> bool:
        """The device answered 401. Return True to try again at once, with the password instead of the token.

        A refused password is not sent again on the next attempts, because the device blocks an address after a few
        wrong ones. The token is: it does not count as a failed login.
        """
        if self._ha_token and not self._token_refused and self._headers and not self._password_refused:
            self._token_refused = True
            return True
        self._password_refused = True
        self._token_refused = False
        if not self.auth_failed:
            self.auth_failed = True
            if self._started and self.on_auth_failed:
                self.on_auth_failed()
        self._first_state.set()  # async_start has its answer
        return False

    async def _run(self) -> None:
        delay = RECONNECT_MIN
        ws_scheme = "wss" if self._cert_sha256 else "ws"
        ssl_param = ssl_for_fingerprint(self._cert_sha256)
        while True:
            try:
                async with self._session.ws_connect(
                    f"{ws_scheme}://{self.host}:{self.port}/api/ws",
                    headers=self._request_headers(),
                    ssl=ssl_param,
                    heartbeat=None,
                ) as ws:
                    self._ws = ws
                    delay = RECONNECT_MIN
                    self._password_refused = self.auth_failed = False
                    if self._instance_id:
                        # Tell the device this connection is Home Assistant (it is what turns its pill green).
                        await ws.send_json(
                            {
                                "cmd": "ha.hello",
                                "instance_id": self._instance_id,
                                "ha_port": self._ha_port,
                                "ha_ssl": self._ha_ssl,
                            }
                        )
                    await self._serve(ws)
            except (aiohttp.ClientError, TimeoutError, OSError) as err:
                _LOGGER.debug("MixPad %s: %s", self.host, err)
                refused = isinstance(err, aiohttp.WSServerHandshakeError) and err.status == 401
                if refused and self._credentials_refused():
                    continue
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
        if kind == "ha_request_stream":
            # A camera card was tapped on the device: it wants to play that camera's stream.
            entity_id = data.get("entity_id") if isinstance(data, dict) else None
            if self.on_stream_request and isinstance(entity_id, str):
                self.on_stream_request(entity_id)
            return
        if kind == "ha_action":
            if self.on_action_request and isinstance(data, dict):
                self.on_action_request(data)
            return
        if kind == "ha_notification_action":
            if isinstance(data, dict):
                kind = "dismiss" if data.get("action") == "dismiss" else "press"
                self._notification_limiter.submit("its notifications", kind, frozenset(), data)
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
        elif kind == "notifications":
            self.state["notifications"] = data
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

    async def async_push_locale(self, locale: dict[str, Any]) -> None:
        """Tell the device the instance's language, country, time zone and units."""
        await self.async_command(cmd="ha.locale", locale=locale)

    async def async_push_entity_states(self, entities: list[dict[str, Any]]) -> None:
        await self.async_command(cmd="ha.entity_states", entities=entities)

    async def async_send_stream(self, entity_id: str, url: str | None = None, error: str | None = None) -> None:
        """Tell the device where a camera's stream can be played from, or why it cannot."""
        payload: dict[str, Any] = {"entity_id": entity_id}
        if url:
            payload["url"] = url
        if error:
            payload["error"] = error
        await self.async_command(cmd="ha.stream", **payload)

    async def async_send_action_result(self, req_id: str, ok: bool, error: str = "") -> None:
        """Report the outcome of a ha_action request back to the device."""
        payload: dict[str, Any] = {"req_id": req_id, "ok": ok}
        if error:
            payload["error"] = error
        await self.async_command(cmd="ha.action_result", **payload)

    async def async_notify(
        self,
        *,
        title: str = "",
        message: str,
        severity: str = "normal",
        color: str | None = None,
        tag: str = "",
        ttl: int | None = None,
        actions: list[dict[str, str]] | None = None,
        sound: str = "",
        volume: int | None = None,
        wake_screen: bool = False,
        keep_awake: bool = False,
        sticky: bool = False,
        hold_to_confirm: bool = False,
        image: str = "",
    ) -> None:
        """Send a volatile notification to the device over the WebSocket link."""
        payload: dict[str, Any] = {
            "title": title,
            "message": message,
            "severity": severity,
        }
        if color:
            payload["color"] = color
        if tag:
            payload["tag"] = tag
        if ttl is not None and ttl > 0:
            payload["ttl"] = ttl
        if actions:
            payload["actions"] = actions
        if sound:
            payload["sound"] = sound
        if volume is not None:
            payload["volume"] = volume
        if wake_screen:
            payload["wake_screen"] = True
        if keep_awake:
            payload["keep_awake"] = True
        if sticky:
            payload["sticky"] = True
        if hold_to_confirm:
            payload["hold_to_confirm"] = True
        if image:
            payload["image"] = image
        await self.async_command(cmd="ha.notify", **payload)

    async def async_clear_notification(self, *, tag: str = "") -> None:
        """Clear volatile notifications matching tag (or all when tag is empty)."""
        payload: dict[str, Any] = {}
        if tag:
            payload["tag"] = tag
        await self.async_command(cmd="ha.notify_clear", **payload)

    async def async_media(self, **params: Any) -> Any:
        return await self.async_command(cmd="media", **params)

    def config(self, namespace: str, key: str) -> str | None:
        return self.state.get("config", {}).get(namespace, {}).get(key)
