<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/bennydiamond/openmixpad-ha/main/custom_components/openmixpad/brand/dark_logo@2x.png">
    <img src="https://raw.githubusercontent.com/bennydiamond/openmixpad-ha/main/custom_components/openmixpad/brand/logo@2x.png" alt="OpenMixPad" width="384">
  </picture>
</p>

# OpenMixPad for Home Assistant

A Home Assistant custom integration (domain `openmixpad`) for an Orvibo MixPad D1 running the
[OpenMixPad firmware](https://github.com/bennydiamond/openmixpad-fw-d1). It gives Home Assistant the dimmer and
screen lights, the built-in speaker as a `media_player` (playback, media browsing, volume, and mute), the
sensors with per-sensor update intervals, the front button as an event, and a subset of the settings, while
pushing selected Home Assistant entity states to the device's touch screen — all over the device's WebSocket
API (`local_push`, no polling, no token on the device).

The firmware repository owns the documentation: how to install and use the integration, the WebSocket
contract it speaks and the sensor reporting policy are in its
[`docs/architecture/web_api_and_ha_integration.md`](https://github.com/bennydiamond/openmixpad-fw-d1/blob/main/docs/architecture/web_api_and_ha_integration.md)
(section 4). This repository is included there as a git submodule at `integrations/home_assistant`.

## What is exposed to the device

By default nothing is: you choose the entities in **Read-only entities to expose** (when you add the device, or later with Reconfigure or Configure). Whatever you choose can be read on the device's screen and in its web console, so keep secrets out of the list. A `text` entity in `password` mode is the usual trap: the mode only makes Home Assistant's own forms show dots, the value is still plain text, the device's web console shows it in clear, and the screen reveals it on a long press. Location (latitude, longitude and the like) is never sent. The details are in the firmware repository's documentation (`secure_communication.md`, section 4).

## What the device may do

Only what you choose in **Controllable entities** (same places), and not without limit, in case a device is ever hijacked:

- Actions on the same entity are at least 0.2 s apart. Faster ones wait their turn, so quick taps and sliders still end where you left them.
- The same action on the same entity is refused after 40 requests in 30 s (100 for sliders and volume buttons), until the device slows down. Home Assistant's log says so once.
- The buttons of the notifications, which can start automations, have the same limits, all notifications together.

## Firmware updates

The **Firmware** update entity compares the version on the device with the latest release of the [firmware](https://github.com/bennydiamond/openmixpad-fw-d1), every three hours. **Install** downloads the release's `full` package in Home Assistant, checks its SHA-256, uploads it to the device and installs it; the device then restarts, so do not cut its power while it runs. **The device needs no internet access for this**, so a MixPad that you block from the internet can still be updated. `homeassistant.update_entity` checks at once.

Beta and release candidate versions are offered only when **Enable beta update channel** is on in the device's web console (**Software Update**; off by default). Turning it off never downgrades: the device is offered the next stable release newer than what it runs.

## When the device cannot be reached

A device that stays unreachable for 10 minutes appears in Home Assistant's **Repairs** (top of the Settings page), and leaves it when it is back. If its address or password changed, use **Reconfigure**: for a device that is not connected, it asks for the address and the password before the entities. A device that refuses both its association token and the saved password appears there at once, and asks for the password.

Once the device is associated, Home Assistant identifies itself with a token, firmware updates included, so changing the password on the device does not disconnect it. The saved password is used when the device no longer accepts the token.

## Installing

Requires Home Assistant 2026.10.0 or newer.

With the [Marketplace](https://www.home-assistant.io/integrations/marketplace/), built into Home Assistant since 2026.11:

1. Open this repository in the Marketplace with the button below, then install *OpenMixPad*. If the Marketplace asks
   you to connect GitHub, do so: it needs that for repositories outside its catalog.

   [![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=bennydiamond&repository=openmixpad-ha&category=integration)

2. Restart Home Assistant if it asks you to (under *Settings, System, Repairs*).
3. If the setup page did not open by itself, add the integration with the button below.

   [![Open your Home Assistant instance and start setting up OpenMixPad.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=openmixpad)

If a button doesn't work, add `https://github.com/bennydiamond/openmixpad-ha` with *Add from link* under
*Settings, Marketplace*, and add *OpenMixPad* under *Settings, Devices & services*.

Without the Marketplace (or on Home Assistant 2026.10), copy `custom_components/openmixpad` into the `custom_components` folder of your Home Assistant
configuration, restart Home Assistant, then do step 3.

## Developing

| Path | Contents |
| :--- | :--- |
| `custom_components/openmixpad/` | The integration |
| `tests/` | Unit tests against a fake device (`tests/conftest.py`) |
| `tests/ha_live/` | End-to-end check against a real Home Assistant and a real device (`scripts/ha.sh check`) |
| `scripts/`, `docker/` | The tooling; Docker with Compose is the only prerequisite |

| Script | What it does |
| :--- | :--- |
| `scripts/test.sh` | The unit tests, in a container that pins Home Assistant (through `pytest-homeassistant-custom-component`, see `docker/Dockerfile`). |
| `scripts/lint.sh` | `ruff`; `--fix` formats. |
| `scripts/release-notes.sh` | The notes of a release: its commits, and the link to the whole difference. |
| `scripts/ha.sh` | A throwaway Home Assistant on this PC with the integration mounted (`up`, `down`, `restart`, `logs`, `reset`), and `check --device IP`, which adds your device to it and exercises it. |

To release, set the version in `manifest.json`, commit, and push the tag (`v0.6.1`): CI runs the tests and lint, then
publishes the release.

CI runs the tests and lint on every push. How the integration behaves on the device's side (the API it uses, the
association, the sensors) is described in the firmware's
[`web_api_and_ha_integration.md`](https://github.com/bennydiamond/openmixpad-fw-d1/blob/main/docs/architecture/web_api_and_ha_integration.md).

## License

Copyright (C) 2026 bennydiamond (https://github.com/bennydiamond)

This program is free software: you can redistribute it and/or modify it under the terms of the GNU General
Public License as published by the Free Software Foundation, either version 3 of the License, or (at your
option) any later version (`GPL-3.0-or-later`). It is distributed in the hope that it will be useful, but
WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR
PURPOSE. See [`LICENSE`](LICENSE) for the full text.

The firmware this integration talks to is a separate work under its own license (see its repository).
