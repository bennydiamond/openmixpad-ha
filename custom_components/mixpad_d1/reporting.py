"""Which readings of a sensor are reported to Home Assistant, and when.

A sensor that jitters by a hundredth of a watt would make Home Assistant record a new state every few seconds, for
nothing. So a reading is reported:

* at once when it is more than a *deadband* away from the value last reported. The deadband grows with the value
  (a percentage of it, never less than a small fixed floor), so 0.02 W is a lot at 1 W and nothing at 100 W;
* otherwise, if it differs at all, once the *refresh interval* has passed since the last report, so that no change
  is lost however small;
* never, if it is the same as the value already reported.

The refresh interval is a setting of the device (`homeassistant.sensor_refresh_sec`, in the web console).
"""

from __future__ import annotations

from dataclasses import dataclass
from time import monotonic  # noqa: F401  (the sensors read the clock from here, and tests replace it)

DEFAULT_REFRESH_SEC = 30.0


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

    def offer(self, value: float | None, now: float, refresh_sec: float) -> bool:
        """Say whether this reading is to be reported now; if it is, remember it as the last one."""
        if value is None:
            changed = self.reported is not None
            self.reported = None
            return changed
        if self.reported is None:
            return self._report(value, now)
        if value == self.reported:
            return False
        if abs(value - self.reported) >= self.deadband.margin(self.reported):
            return self._report(value, now)
        if now - self._reported_at >= refresh_sec:
            return self._report(value, now)
        return False

    def _report(self, value: float, now: float) -> bool:
        self.reported, self._reported_at = value, now
        return True


def refresh_seconds(state: dict) -> float:
    """The refresh interval the device is set to, from its `homeassistant` config (30 s when absent)."""
    raw = state.get("config", {}).get("homeassistant", {}).get("sensor_refresh_sec")
    try:
        return max(float(raw), 1.0)
    except TypeError, ValueError:
        return DEFAULT_REFRESH_SEC
