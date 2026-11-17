# OpenMixPad for Home Assistant

A Home Assistant custom integration (domain `openmixpad`) for an Orvibo MixPad D1 running the
[OpenMixPad firmware](https://github.com/bennydiamond/mixpad_rea). It gives Home Assistant the dimmer and
screen lights, the sensors with per-sensor update intervals, the front button as an event and a subset of the
settings, over the device's WebSocket API (`local_push`, no polling, no token on the device).

The firmware repository owns the documentation: how to install and use the integration, the WebSocket
contract it speaks and the sensor reporting policy are in its
[`docs/architecture/web_api_and_ha_integration.md`](https://github.com/bennydiamond/mixpad_rea/blob/main/docs/architecture/web_api_and_ha_integration.md)
(section 4). This repository is included there as a git submodule at `integrations/home_assistant`.

## Installing

Copy `custom_components/openmixpad` into the `custom_components` folder of your Home Assistant configuration and
restart Home Assistant, then add *OpenMixPad* under *Settings, Devices & services*. The layout also suits HACS
as a custom repository.

## Developing

| Path | Contents |
| :--- | :--- |
| `custom_components/openmixpad/` | The integration |
| `tests/` | Unit tests against a fake device (`tests/conftest.py`) |
| `pytest.ini`, `ruff.toml` | Test and lint configuration |

From a checkout of the firmware repository, `scripts/test.sh ha` and `scripts/lint.sh` run the tests and ruff
in a container that pins Home Assistant (through `pytest-homeassistant-custom-component`, see its
`docker/Dockerfile.ha`), and `scripts/ha.sh` runs a real Home Assistant with this integration mounted, to try it
against a real device. On its own, with the same pinned versions installed, `pytest` and
`ruff check . && ruff format --check .` from this directory do the same.

Commit a change here first, then commit the new submodule pointer in the firmware repository.

## License

No license has been chosen yet; until one is added, all rights reserved.
