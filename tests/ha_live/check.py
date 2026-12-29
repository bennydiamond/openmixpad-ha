"""Tries the integration end to end: a running Home Assistant (scripts/ha.sh up) and a real device.

Run it with `scripts/ha.sh check`. It onboards Home Assistant if that has not happened, adds the device through
the real config flow, compares what Home Assistant shows with what the device's own API says, and exercises the
light and two settings, putting each back. Not a pytest suite: it needs hardware, so it never runs in
`scripts/test.sh`.
"""

from __future__ import annotations

import asyncio
import sys
import time
from typing import Any

import aiohttp

HA = "http://127.0.0.1:8123"
CLIENT = f"{HA}/"
USER, PASSWORD = "dev", "mixpad-dev"
results: list[tuple[bool, str, str]] = []


def check(name: str, passed: bool, detail: str = "") -> bool:
    results.append((passed, name, detail))
    print(f"  {'PASS' if passed else 'FAIL'}  {name}" + (f"   [{detail}]" if detail else ""), flush=True)
    return passed


async def get_token(s: aiohttp.ClientSession) -> str:
    async with s.get(f"{HA}/api/onboarding") as r:
        steps = await r.json() if r.status == 200 else []
    if any(st["step"] == "user" and not st["done"] for st in steps):
        print("Onboarding Home Assistant (user dev)")
        async with s.post(
            f"{HA}/api/onboarding/users",
            json={"client_id": CLIENT, "name": "Dev", "username": USER, "password": PASSWORD, "language": "en"},
        ) as r:
            code = (await r.json())["auth_code"]
        token = await exchange(s, code)
        h = {"Authorization": f"Bearer {token}"}
        for step, body in (
            ("core_config", {}),
            ("analytics", {}),
            ("integration", {"client_id": CLIENT, "redirect_uri": CLIENT}),
        ):
            async with s.post(f"{HA}/api/onboarding/{step}", json=body, headers=h):
                pass
        return token
    async with s.post(
        f"{HA}/auth/login_flow",
        json={"client_id": CLIENT, "handler": ["homeassistant", None], "redirect_uri": CLIENT},
    ) as r:
        flow = await r.json()
    async with s.post(
        f"{HA}/auth/login_flow/{flow['flow_id']}", json={"client_id": CLIENT, "username": USER, "password": PASSWORD}
    ) as r:
        res = await r.json()
    if res.get("type") != "create_entry":
        sys.exit(f"cannot sign in as {USER}: {res} (scripts/ha.sh reset starts over)")
    return await exchange(s, res["result"])


async def exchange(s: aiohttp.ClientSession, code: str) -> str:
    async with s.post(
        f"{HA}/auth/token", data={"grant_type": "authorization_code", "code": code, "client_id": CLIENT}
    ) as r:
        return (await r.json())["access_token"]


class Ha:
    def __init__(self, s: aiohttp.ClientSession, token: str) -> None:
        self.s, self.h = s, {"Authorization": f"Bearer {token}"}
        self.token = token

    async def get(self, path: str) -> Any:
        async with self.s.get(f"{HA}{path}", headers=self.h) as r:
            return await r.json()

    async def post(self, path: str, body: dict | None = None) -> Any:
        async with self.s.post(f"{HA}{path}", json=body or {}, headers=self.h) as r:
            return await r.json()

    async def ws(self, msg_type: str, **kw: Any) -> Any:
        async with self.s.ws_connect(f"{HA}/api/websocket") as ws:
            await ws.receive_json()
            await ws.send_json({"type": "auth", "access_token": self.token})
            await ws.receive_json()
            await ws.send_json({"id": 1, "type": msg_type, **kw})
            return (await ws.receive_json())["result"]

    async def state(self, entity_id: str) -> dict:
        return await self.get(f"/api/states/{entity_id}")

    async def wait(self, entity_id: str, pred, timeout: float = 4.0) -> dict:
        end = time.monotonic() + timeout
        st: dict = {}
        while time.monotonic() < end:
            st = await self.state(entity_id)
            if st and pred(st):
                return st
            await asyncio.sleep(0.15)
        return st


async def device_get(s: aiohttp.ClientSession, host: str, path: str) -> Any:
    async with s.get(f"https://{host}{path}", ssl=False) as r:
        return await r.json()


async def device_post(s: aiohttp.ClientSession, host: str, path: str, body: dict) -> None:
    async with s.post(f"https://{host}{path}", json=body, ssl=False):
        pass


async def main(host: str) -> int:
    async with aiohttp.ClientSession() as s:
        ha = Ha(s, await get_token(s))
        print("Home Assistant", (await ha.get("/api/config"))["version"], "-> device", host)

        # -- add the device through the real config flow ------------------------------------------------
        entries = [e for e in await ha.get("/api/config/config_entries/entry") if e["domain"] == "openmixpad"]
        if not entries:
            flow = await ha.post("/api/config/config_entries/flow", {"handler": "openmixpad"})
            res = await ha.post(f"/api/config/config_entries/flow/{flow['flow_id']}", {"host": host, "port": 443})
            # Leave the device as it is: no password, no entities.
            while res.get("step_id") in ("set_password", "exposed", "controllable") and not res.get("errors"):
                res = await ha.post(f"/api/config/config_entries/flow/{flow['flow_id']}", {})
            check("config flow creates the entry", res.get("type") == "create_entry", str(res.get("type")))
            await asyncio.sleep(3)
            entries = [e for e in await ha.get("/api/config/config_entries/entry") if e["domain"] == "openmixpad"]
        check(
            "entry is loaded",
            bool(entries) and entries[0]["state"] == "loaded",
            entries[0]["state"] if entries else "none",
        )
        if not entries or entries[0]["state"] != "loaded":
            return 1

        info = await device_get(s, host, "/api/info")
        prefix = info["device_id"] + "_"
        registry = [e for e in await ha.ws("config/entity_registry/list") if e["platform"] == "openmixpad"]
        ids = {e["unique_id"].removeprefix(prefix): e["entity_id"] for e in registry}
        enabled = {k: v for k, v in ids.items() if not next(e for e in registry if e["entity_id"] == v)["disabled_by"]}
        print(f"\n{len(registry)} entities registered, {len(enabled)} enabled")
        check(
            "the expected entities exist",
            {
                "dimmer",
                "display",
                "voltage",
                "power",
                "illuminance",
                "button",
                "curve",
                "night_mode",
                "hold_threshold",
                "night_start",
            }
            <= set(ids),
            ", ".join(sorted(set(ids))[:6]) + " ...",
        )

        # -- what Home Assistant shows against what the device says --------------------------------------
        print("\nStates against the device")
        states = {k: await ha.state(v) for k, v in enabled.items()}
        # Event and button entities read "unknown" until their first trigger, so they only have to be available.
        unavailable = [
            k
            for k, st in states.items()
            if st["state"] == "unavailable"
            or (st["state"] == "unknown" and not st["entity_id"].startswith(("event.", "button.")))
        ]
        check(
            "no enabled entity is unavailable (or unknown, apart from events/buttons)",
            not unavailable,
            ", ".join(unavailable),
        )
        sensors = await device_get(s, host, "/api/sensors")
        dimmer = await device_get(s, host, "/api/dimmer")
        check(
            "dimmer light matches the device",
            states["dimmer"]["state"] == ("on" if dimmer["State"] else "off"),
            f"HA {states['dimmer']['state']}, device {dimmer['state']}",
        )
        # Home Assistant holds back small changes (reporting.py), so it may trail the device by the jitter.
        ha_v, dev_v = float(states["voltage"]["state"]), float(sensors["power_meter"]["voltage_v"])
        check(
            "voltage matches (within the reporting deadband)",
            abs(ha_v - dev_v) <= 1.5,
            f"HA {ha_v} V, device {dev_v} V",
        )
        check(
            "illuminance is a number",
            float(states["illuminance"]["state"]) >= 0,
            f"{states['illuminance']['state']} lx",
        )
        check(
            "night mode start is the device's",
            states["night_start"]["state"][:5]
            == (await device_get(s, host, "/api/config/display"))["settings"]["night_start"],
            states["night_start"]["state"],
        )
        devices = await ha.ws("config/device_registry/list")
        dev = next((d for d in devices if any(i[0] == "openmixpad" for i in d["identifiers"])), {})
        check(
            "device page shows the real software version",
            dev.get("sw_version") == info["sw_version"],
            f"HA {dev.get('sw_version')}, device {info['sw_version']}",
        )
        check("event entity for the button exists", "button" in ids and ids["button"].startswith("event."))

        # -- controls, each put back ------------------------------------------------------------------
        print("\nControls (restored afterwards)")
        light, hold = ids["dimmer"], ids["hold_threshold"]
        power_on = ids["power_on"]
        orig_dimmer = await device_get(s, host, "/api/dimmer")
        orig_hold = (await device_get(s, host, "/api/config/button"))["settings"]["hold_threshold_ms"]
        orig_power_on = (await device_get(s, host, "/api/config/dimmer"))["settings"]["power_on"]
        try:
            await ha.post("/api/services/light/turn_on", {"entity_id": light, "brightness": 128})
            st = await ha.wait(light, lambda x: x["attributes"].get("brightness") == 128)
            d = await device_get(s, host, "/api/dimmer")
            check(
                "light.turn_on brightness 128 -> device 50%, HA follows by push",
                d["Brightness"] == 50 and st["attributes"].get("brightness") == 128,
                f"device {d['Brightness']}%, HA brightness {st['attributes'].get('brightness')}",
            )

            await ha.post("/api/services/light/turn_off", {"entity_id": light})
            st = await ha.wait(light, lambda x: x["state"] == "off", timeout=8)
            d = await device_get(s, host, "/api/dimmer")
            check(
                "light.turn_off -> device off, HA follows",
                d["State"] is False and st["state"] == "off",
                f"device State={d['State']}, HA {st['state']}",
            )

            new_hold = str(int(orig_hold) + 50)
            await ha.post("/api/services/number/set_value", {"entity_id": hold, "value": int(new_hold)})
            st = await ha.wait(
                hold, lambda x: x["state"] not in ("unavailable",) and float(x["state"]) == float(new_hold)
            )
            d = (await device_get(s, host, "/api/config/button"))["settings"]["hold_threshold_ms"]
            check(
                "number.set_value hold time -> device config, HA follows",
                d == new_hold and float(st["state"]) == float(new_hold),
                f"device {d} ms, HA {st['state']}",
            )

            other = "on" if orig_power_on != "on" else "off"
            await ha.post("/api/services/select/select_option", {"entity_id": power_on, "option": other})
            st = await ha.wait(power_on, lambda x: x["state"] == other)
            d = (await device_get(s, host, "/api/config/dimmer"))["settings"]["power_on"]
            check(
                "select_option after power loss -> device config, HA follows",
                d == other and st["state"] == other,
                f"device {d}, HA {st['state']}",
            )
        finally:
            await device_post(s, host, "/api/config/button", {"hold_threshold_ms": orig_hold})
            await device_post(s, host, "/api/config/dimmer", {"power_on": orig_power_on})
            await device_post(
                s,
                host,
                "/api/dimmer",
                {
                    "state": "ON" if orig_dimmer["State"] else "OFF",
                    **({"brightness_pct": orig_dimmer["Brightness"]} if orig_dimmer["State"] else {}),
                },
            )
            await asyncio.sleep(1.5)
            restored = await device_get(s, host, "/api/dimmer")
            print(
                f"\nRestored: light {restored['state']} at {restored['brightness']}%, "
                f"hold {orig_hold} ms, power-on {orig_power_on}"
            )

    failed = [r for r in results if not r[0]]
    print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1])))
