"""Which readings of a sensor are reported to Home Assistant, and when.

A sensor that jitters by a hundredth of a watt would make Home Assistant record a new state every few seconds, for
nothing. Each sensor has a *minimum* and a *maximum* interval (settings of the device, in the web console) and a
*deadband*. A reading is reported:

* never sooner than the minimum interval after the last report, however big the change: a reading that arrives
  sooner is held, and goes out (with the latest value) as soon as the minimum has passed;
* at once, once that minimum has passed, when it is more than the deadband away from the value last reported. The
  deadband is the larger of a *minimum delta* (in the sensor's own unit, a setting of the device) and, for power,
  voltage, current and illuminance, a built-in *percentage* of the value, so it grows with the load: 0.02 W is a lot
  at 1 W and nothing at 100 W;
* otherwise, if it differs at all, once the maximum interval has passed since the last report, so that no change is
  lost however small. The interval counts from the last report, small or big;
* never, if it is the same as the value already reported.
"""

from __future__ import annotations

from dataclasses import dataclass
from time import monotonic  # noqa: F401  (the sensors read the clock from here, and tests replace it)

# Used when the device does not send its settings (firmware from before they existed).
DEFAULT_MIN_SEC = 0.0
DEFAULT_MAX_SEC = 30.0


@dataclass(frozen=True)
class Deadband:
    """How far a reading must move from the last reported one to be reported at once."""

    floor: float  # in the sensor's own unit
    relative: float = 0.0  # as a fraction of the value last reported

    def margin(self, reported: float) -> float:
        return max(self.floor, self.relative * abs(reported))


class Reporter:
    """Applies the rule above to the readings of one sensor."""

    def __init__(self, deadband: Deadband) -> None:
        self.deadband = deadband
        self.reported: float | None = None
        self._reported_at = 0.0

    def reset(self) -> None:
        """Forget what was reported (the device went away): the next reading is reported."""
        self.reported = None

    def offer(
        self, value: float | None, now: float, min_sec: float, max_sec: float, deadband: Deadband | None = None
    ) -> bool:
        """Say whether this reading is to be reported now; if it is, remember it as the last one.

        `deadband` is the one in force now (the settings can change while the sensor runs); without it, the one the
        reporter was made with.
        """
        if value is None:
            changed = self.reported is not None
            self.reported = None
            return changed
        if self.reported is None:
            return self._report(value, now)
        if value == self.reported:
            return False
        since = now - self._reported_at
        if since < min_sec:
            return False
        if abs(value - self.reported) >= (deadband or self.deadband).margin(self.reported) or since >= max_sec:
            return self._report(value, now)
        return False

    def _report(self, value: float, now: float) -> bool:
        self.reported, self._reported_at = value, now
        return True


def intervals(state: dict, sensor: str) -> tuple[float, float]:
    """The (minimum, maximum) seconds between two reports of a sensor, from the device's `homeassistant` config.

    `sensor` is the name in that config ("power", "energy", ...). A minimum above the maximum cannot be set on the
    device; if it ever arrives that way the maximum wins.
    """
    cfg = state.get("config", {}).get("homeassistant", {})

    def number(key: str, default: float) -> float:
        try:
            return max(float(cfg[f"{sensor}_{key}_sec"]), 0.0)
        except KeyError, TypeError, ValueError:
            return default

    lo, hi = number("min", DEFAULT_MIN_SEC), number("max", DEFAULT_MAX_SEC)
    return min(lo, hi), hi


def deadband(state: dict, sensor: str, default: Deadband) -> Deadband:
    """The deadband for a sensor: the device's `<sensor>_delta` (in the sensor's unit) as the floor, and the built-in
    percentage of `default` (not a setting) as the share of the value.

    A delta that is missing or unreadable (firmware from before the setting) falls back to the default's.
    """
    cfg = state.get("config", {}).get("homeassistant", {})
    try:
        floor = max(float(cfg[f"{sensor}_delta"]), 0.0)
    except KeyError, TypeError, ValueError:
        floor = default.floor
    return Deadband(floor=floor, relative=default.relative)
