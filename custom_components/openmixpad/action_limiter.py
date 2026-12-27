"""Limits how often one device may act on Home Assistant.

The device limits nothing itself, and one that was hijacked would ignore its own limit, so it is enforced here, at two
levels:

1. The actions on an entity are at least MIN_INTERVAL apart. One that comes sooner waits, so that a slider still ends on
   its last value and a light tapped twice still ends as it began.
2. An action (a service on an entity) asked for more often than its limit within WINDOW seconds is refused. Refused
   requests count too: it stays blocked until the device calms down.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Callable
from typing import Any

_LOGGER = logging.getLogger(__name__)

MIN_INTERVAL = 0.2  # also how often the device's sliders send
MAX_WAITING = 5  # per entity: a second of fast taps; what is beyond would act long after the finger left

WINDOW = 30.0
MAX_PRESSES = 40  # turn on, toggle, next track...
MAX_ADJUSTMENTS = 100  # setting a value, and the volume steps: 20 s of dragging without a pause

_VOLUME_STEPS = frozenset({"volume_up", "volume_down"})

# Each of these requests changes something more, so none may stand for another. The rest ask for a state: only the
# latest matters. The volume steps are left out on purpose: the device repeats them every 140 ms while the button is
# held, and if they all waited the volume would go on after the finger left.
_EACH_COUNTS = frozenset(
    {
        "toggle",
        "press",
        "dismiss",
        "trigger",
        "increment",
        "decrement",
        "change",  # timer: adds to the time left
        "clean_area",
        "update_item",
        "media_next_track",
        "media_previous_track",
        "media_play_pause",
    }
)

type Payload = dict[str, Any]


class _Entity:
    """What an entity waits for."""

    def __init__(self) -> None:
        self.next_at = 0.0
        self.waiting: deque[tuple[str, frozenset[str], Payload]] = deque()
        self.timer: asyncio.TimerHandle | None = None


class ActionLimiter:
    """Passes the actions of one device on to `run`, or answers them itself.

    `replaced` gets an action that a newer one made useless, `refused` one that is not going to run.
    """

    def __init__(
        self,
        run: Callable[[Payload], None],
        replaced: Callable[[Payload], None],
        refused: Callable[[Payload], None],
    ) -> None:
        self._run = run
        self._replaced = replaced
        self._refused = refused
        self._entities: dict[str, _Entity] = {}
        self._requests: dict[tuple[str, str], deque[float]] = {}
        self._blocked: set[tuple[str, str]] = set()

    def submit(self, entity_id: str, service: str, sets: frozenset[str], payload: Payload) -> None:
        """Take one action, which `sets` these parameters.

        The caller passes only known ids, services and parameters, as a record is kept for each action.
        """
        now = asyncio.get_running_loop().time()
        if self._over_limit(entity_id, service, sets, now):
            self._refused(payload)
            return
        entity = self._entities.setdefault(entity_id, _Entity())
        if not entity.waiting and now >= entity.next_at:
            entity.next_at = now + MIN_INTERVAL
            self._run(payload)
            return
        if entity.waiting and service not in _EACH_COUNTS and entity.waiting[-1][:2] == (service, sets):
            self._replaced(entity.waiting.pop()[2])
        elif len(entity.waiting) >= MAX_WAITING:
            self._refused(payload)
            return
        entity.waiting.append((service, sets, payload))
        if entity.timer is None:
            self._schedule(entity)

    def stop(self) -> None:
        """Forget what waits."""
        for entity in self._entities.values():
            if entity.timer is not None:
                entity.timer.cancel()
        self._entities.clear()

    def _schedule(self, entity: _Entity) -> None:
        entity.timer = asyncio.get_running_loop().call_at(entity.next_at, self._run_next, entity)

    def _run_next(self, entity: _Entity) -> None:
        entity.timer = None
        payload = entity.waiting.popleft()[2]
        entity.next_at = asyncio.get_running_loop().time() + MIN_INTERVAL
        if entity.waiting:
            self._schedule(entity)
        self._run(payload)

    def _over_limit(self, entity_id: str, service: str, sets: frozenset[str], now: float) -> bool:
        key = (entity_id, service)
        adjusts = service in _VOLUME_STEPS or (bool(sets) and service not in _EACH_COUNTS)
        limit = MAX_ADJUSTMENTS if adjusts else MAX_PRESSES
        requests = self._requests.setdefault(key, deque(maxlen=MAX_ADJUSTMENTS + 1))
        requests.append(now)
        # The request that is `limit` before this one: still in the window means this one is over the limit.
        if len(requests) <= limit or now - requests[-1 - limit] >= WINDOW:
            self._blocked.discard(key)
            return False
        if key not in self._blocked:  # once per burst
            self._blocked.add(key)
            _LOGGER.warning(
                "The device asked for %s on %s more than %d times in %d s: refused until it slows down",
                service or "an unknown service",
                entity_id or "entities it may not control",
                limit,
                WINDOW,
            )
        return True
