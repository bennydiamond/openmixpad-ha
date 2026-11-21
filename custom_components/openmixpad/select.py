"""Selects: dimming curve, power-loss behaviour, and active LCD page."""

from __future__ import annotations

import contextlib
import json
import logging
from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MixpadConfigEntry
from .api import MixpadError
from .entity import DIMMER_ONLY_KEYS, MixpadEntity, is_switch_mode, remove_dimmer_only

_LOGGER = logging.getLogger(__name__)

# pl7211.CurveNames in the firmware; the device refuses any other name.
CURVES = ["led_cutin", "logarithmic", "linear", "incandescent", "high_thresh", "scurve"]
POWER_ON = ["restore", "on", "off"]


def _parse_lcd_pages(ui_cfg: dict[str, Any]) -> list[tuple[str, str]]:
    """Return [(page_id, option_label), ...] starting with Page 0."""
    p0_id = "page_0"
    p0_title = ""
    raw_main = ui_cfg.get("main_page")
    if isinstance(raw_main, str) and raw_main.strip():
        with contextlib.suppress(ValueError, TypeError):
            main_obj = json.loads(raw_main)
            if isinstance(main_obj, dict):
                p0_id = str(main_obj.get("id") or "page_0").strip() or "page_0"
                p0_title = str(main_obj.get("title") or "").strip()

    pages: list[tuple[str, str]] = [(p0_id, f"Page 0: {p0_title}" if p0_title else "Page 0")]

    raw_pages = ui_cfg.get("pages")
    if isinstance(raw_pages, str) and raw_pages.strip():
        with contextlib.suppress(ValueError, TypeError):
            parsed = json.loads(raw_pages)
            if isinstance(parsed, list):
                for idx, item in enumerate(parsed, start=1):
                    if not isinstance(item, dict):
                        continue
                    pid = str(item.get("id") or f"page_{idx}").strip() or f"page_{idx}"
                    title = str(item.get("title") or "").strip()
                    pages.append((pid, f"Page {idx}: {title}" if title else f"Page {idx}"))

    return pages


async def async_setup_entry(
    hass: HomeAssistant, entry: MixpadConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    client = entry.runtime_data
    entities: list[SelectEntity] = [MixpadPowerOnSelect(client), MixpadLcdPageSelect(client)]
    if is_switch_mode(client.state):  # there is no curve to choose for a switch
        remove_dimmer_only(hass, "select", client, DIMMER_ONLY_KEYS)
    else:
        entities.insert(0, MixpadCurveSelect(client))
    async_add_entities(entities)


class MixpadCurveSelect(MixpadEntity, SelectEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "curve"
    _attr_options = CURVES

    def __init__(self, client) -> None:
        super().__init__(client, "curve")

    @property
    def current_option(self) -> str | None:
        value = self.client.state.get("dimmer", {}).get("curve")
        return value if value in CURVES else None

    async def async_select_option(self, option: str) -> None:
        # The `dimmer` command applies the curve to the hardware as well as saving it.
        await self.client.async_command(cmd="dimmer", curve=option)


class MixpadPowerOnSelect(MixpadEntity, SelectEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "power_on"
    _attr_options = POWER_ON

    def __init__(self, client) -> None:
        super().__init__(client, "power_on")

    @property
    def current_option(self) -> str | None:
        value = self.client.config("dimmer", "power_on")
        return value if value in POWER_ON else None

    async def async_select_option(self, option: str) -> None:
        await self.client.async_set_config("dimmer", power_on=option)


class MixpadLcdPageSelect(MixpadEntity, SelectEntity):
    """Selects which page is shown on the MixPad LCD."""

    _attr_translation_key = "lcd_page"

    def __init__(self, client) -> None:
        super().__init__(client, "lcd_page")
        self._pages: list[tuple[str, str]] = self._read_pages()
        self._last_raw_pages: str | None = self._raw_pages()
        idx = self._read_current_page_index()
        self._last_current_page: int = idx
        self._selected_page_id: str = self._pages[idx][0] if 0 <= idx < len(self._pages) else self._pages[0][0]

    def _ui_cfg(self) -> dict[str, Any]:
        cfg = self.client.state.get("config", {}).get("ui", {})
        return cfg if isinstance(cfg, dict) else {}

    def _raw_pages(self) -> str | None:
        raw = self._ui_cfg().get("pages")
        return raw if isinstance(raw, str) else None

    def _read_pages(self) -> list[tuple[str, str]]:
        return _parse_lcd_pages(self._ui_cfg())

    def _read_current_page_index(self) -> int:
        raw = self.client.state.get("display", {}).get("current_page", 0)
        try:
            return max(0, int(raw))
        except TypeError, ValueError:
            return 0

    async def _async_reset_to_page0(self) -> None:
        try:
            await self.client.async_command(cmd="ui.set_page", page=0)
        except MixpadError as err:
            _LOGGER.debug("Failed to reset LCD to page 0 after page deletion: %s", err)

    def _on_client_update(self) -> None:
        new_pages = self._read_pages()
        raw_pages = self._raw_pages()
        pages_changed = raw_pages != self._last_raw_pages or new_pages != self._pages
        cur_idx = self._read_current_page_index()
        page_idx_changed = cur_idx != self._last_current_page

        if pages_changed:
            self._pages = new_pages
            self._last_raw_pages = raw_pages
            valid_ids = {pid for pid, _ in new_pages}
            if self._selected_page_id not in valid_ids:
                # The selected page was deleted in the LCD UI Editor: return to Page 0.
                self._selected_page_id = new_pages[0][0]
                self._last_current_page = 0
                self.client.state.setdefault("display", {})["current_page"] = 0
                if self.hass is not None and self.client.connected:
                    self.hass.async_create_task(self._async_reset_to_page0())
            elif page_idx_changed and 0 <= cur_idx < len(new_pages):
                self._last_current_page = cur_idx
                self._selected_page_id = new_pages[cur_idx][0]
        elif page_idx_changed:
            self._last_current_page = cur_idx
            if 0 <= cur_idx < len(self._pages):
                self._selected_page_id = self._pages[cur_idx][0]

        super()._on_client_update()

    @property
    def options(self) -> list[str]:
        return [label for _, label in self._pages]

    @property
    def current_option(self) -> str | None:
        for pid, label in self._pages:
            if pid == self._selected_page_id:
                return label
        return self._pages[0][1] if self._pages else None

    async def async_select_option(self, option: str) -> None:
        for idx, (pid, label) in enumerate(self._pages):
            if label == option:
                await self.client.async_command(cmd="ui.set_page", page=idx)
                self._selected_page_id = pid
                self._last_current_page = idx
                self.client.state.setdefault("display", {})["current_page"] = idx
                self.async_write_ha_state()
                return
        raise ValueError(f"Unknown LCD page option: {option}")
