"""Fire detection: turns raw sensor readings into sensor states and events.

Two kinds of readings are understood (they can be mixed on the same system):

* **Legacy verdict** - a plain ``0`` / ``1`` (``S3:1``). The Arduino already decided
  "fire / no fire", so the value is trusted immediately (this is the original v1
  behaviour and keeps old sketches working).
* **Raw multi-sensor reading** - a :class:`SensorReading` with flame, smoke (MQ-2)
  and temperature. These are combined by **sensor fusion**:

      score = 0.40*flame + 0.30*smoke_norm + 0.30*temp_norm (+ rate-of-rise bonus)

  score >= WARN_SCORE -> WARNING (early warning)   score >= FIRE_SCORE -> FIRE

  Extra rules that make the detector robust:

  * a flame that appears for only a moment (sun glare, lighter flick) must persist for
    ``FLAME_CONFIRM_SAMPLES`` samples before it alone can raise a FIRE,
  * going UP is immediate, going DOWN needs ``CLEAR_CONFIRM_SAMPLES`` calm samples
    (hysteresis -> no flickering alarm),
  * implausible values (open circuit, short) are treated as a sensor fault and ignored,
  * a sensor that stops reporting becomes OFFLINE, but a sensor that was in FIRE stays
    in FIRE (fail-safe: a burnt-out sensor must never "clear" a fire).

Any object with a ``read_sensor_data()`` method is a valid data source
(see :class:`SensorSource`); ``simulator.py`` and ``serial_reader.py`` both provide one.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Mapping, Protocol, Union

import config


# --------------------------------------------------------------------------
# Readings
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class SensorReading:
    """Raw values of one room node. ``None`` = that sensor is not installed / not valid."""

    flame: int | None = None        # 1 = flame seen, 0 = not
    smoke: float | None = None      # MQ-2 ADC value 0..1023
    temp: float | None = None       # degrees Celsius

    def sanitised(self) -> "SensorReading":
        """Replace implausible values with ``None`` (sensor fault)."""
        flame = self.flame if self.flame in (0, 1) else None
        smoke, temp = self.smoke, self.temp
        lo, hi = config.VALID_SMOKE_RANGE
        if smoke is None or isinstance(smoke, float) and math.isnan(smoke) or not lo <= smoke <= hi:
            smoke = None
        lo, hi = config.VALID_TEMP_RANGE_C
        if temp is None or isinstance(temp, float) and math.isnan(temp) or not lo <= temp <= hi:
            temp = None
        return SensorReading(flame, smoke, temp)


Reading = Union[int, SensorReading]


class SensorSource(Protocol):
    """Interface every data source (simulator / Arduino) must provide."""

    def read_sensor_data(self) -> dict[str, Reading]:
        """Latest readings, e.g. ``{"S1": 0, "S3": SensorReading(1, 640, 71.0)}``."""
        ...


@dataclass(frozen=True)
class FusionParams:
    """All tunable numbers of the fusion algorithm (defaults come from config.py)."""

    smoke_warn: float = config.SMOKE_WARN_ADC
    smoke_fire: float = config.SMOKE_FIRE_ADC
    temp_warn: float = config.TEMP_WARN_C
    temp_fire: float = config.TEMP_FIRE_C
    temp_hard: float = config.TEMP_HARD_C
    w_flame: float = config.W_FLAME
    w_smoke: float = config.W_SMOKE
    w_temp: float = config.W_TEMP
    rate_window_s: float = config.RATE_WINDOW_S
    rate_min_span_s: float = config.RATE_MIN_SPAN_S
    rate_threshold: float = config.RATE_THRESHOLD_C_PER_MIN
    rate_bonus: float = config.RATE_BONUS
    warn_score: float = config.WARN_SCORE
    fire_score: float = config.FIRE_SCORE
    flame_confirm: int = config.FLAME_CONFIRM_SAMPLES
    clear_confirm: int = config.CLEAR_CONFIRM_SAMPLES


# --------------------------------------------------------------------------
# State + events
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class HistoryPoint:
    """One stored sample (for the live charts)."""

    ts: datetime
    temp: float | None
    smoke: float | None
    flame: int | None
    score: float
    status: str


@dataclass
class SensorState:
    """Current state of one room node (flame + smoke + temperature)."""

    sensor_id: str
    room_id: str
    status: str = config.STATUS_NORMAL
    last_updated: datetime | None = None      # when the status last CHANGED
    flame: int | None = None
    smoke: float | None = None
    temp: float | None = None
    score: float = 0.0                         # fusion score 0..1
    temp_rate: float = 0.0                     # deg C / minute (least-squares slope)
    online: bool = True
    last_seen: datetime | None = None
    flame_streak: int = 0
    calm_streak: int = 0
    history: deque = field(default_factory=lambda: deque(maxlen=config.HISTORY_POINTS))
    _temps: deque = field(default_factory=deque, repr=False)   # (epoch seconds, temp)

    @property
    def is_fire(self) -> bool:
        return self.status == config.STATUS_FIRE

    @property
    def is_warning(self) -> bool:
        return self.status == config.STATUS_WARNING


@dataclass(frozen=True)
class FireEvent:
    """A change of state of one sensor (goes into the event log)."""

    timestamp: datetime
    sensor_id: str
    room_id: str
    room_name: str
    event: str  # one of the config.EVENT_* names


def reading_to_status(value: int) -> str:
    """Legacy protocol: 1 = fire, 0 = normal."""
    return config.STATUS_FIRE if int(value) == 1 else config.STATUS_NORMAL


_RANK = {config.STATUS_NORMAL: 0, config.STATUS_WARNING: 1, config.STATUS_FIRE: 2}


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def _slope_per_minute(points: deque) -> float | None:
    """Least-squares slope of (time, temperature) points in deg C per minute."""
    n = len(points)
    if n < 3:
        return None
    mean_t = sum(p[0] for p in points) / n
    mean_v = sum(p[1] for p in points) / n
    var = sum((p[0] - mean_t) ** 2 for p in points)
    if var == 0:
        return None
    cov = sum((p[0] - mean_t) * (p[1] - mean_v) for p in points)
    return cov / var * 60.0


class FireDetector:
    """Keeps the state of all sensors and reports what changed."""

    def __init__(
        self,
        sensor_map: Mapping[str, str],
        room_names: Mapping[str, str],
        params: FusionParams | None = None,
    ) -> None:
        now = datetime.now()
        self.params = params or FusionParams()
        self._room_names = dict(room_names)
        self._sensors: dict[str, SensorState] = {
            sid: SensorState(sensor_id=sid, room_id=rid, last_updated=now)
            for sid, rid in sensor_map.items()
        }
        self._epoch = now                        # start of the "no data yet" grace period
        self.unknown_sensors: set[str] = set()   # ids received but not in the mapping

    # ------------------------------------------------------------- updating
    def update(self, readings: Mapping[str, Reading], now: datetime | None = None) -> list[FireEvent]:
        """Apply new readings. Returns one event per sensor whose level CHANGED."""
        now = now or datetime.now()
        events: list[FireEvent] = []
        for sensor_id, value in readings.items():
            state = self._sensors.get(sensor_id)
            if state is None:
                self.unknown_sensors.add(sensor_id)
                continue
            if isinstance(value, SensorReading):
                new_status = self._fuse(state, value.sanitised(), now)
                events += self._transition(state, new_status, now, hysteresis=True)
            else:                                         # legacy verdict 0 / 1
                state.flame, state.smoke, state.temp = int(value), None, None
                state.score = 1.0 if int(value) == 1 else 0.0
                state.temp_rate, state.flame_streak, state.calm_streak = 0.0, 0, 0
                events += self._transition(state, reading_to_status(value), now, hysteresis=False)
            state.history.append(HistoryPoint(now, state.temp, state.smoke, state.flame,
                                              state.score, state.status))
        return events

    def apply_staleness(
        self, last_seen: Mapping[str, float] | None, now: datetime, timeout: float = config.SENSOR_TIMEOUT_S
    ) -> list[FireEvent]:
        """Mark sensors OFFLINE when they have not reported for ``timeout`` seconds.

        ``last_seen`` maps sensor id -> epoch seconds of the last received line.
        A sensor that is currently in FIRE keeps its FIRE state (fail-safe).
        """
        events: list[FireEvent] = []
        seen = last_seen or {}
        for sid, state in self._sensors.items():
            ts = seen.get(sid)
            age = (now.timestamp() - ts) if ts is not None else (now - self._epoch).total_seconds()
            state.last_seen = datetime.fromtimestamp(ts) if ts is not None else None
            online = age <= timeout
            if online != state.online:
                state.online = online
                events.append(self._event(state, now, config.EVENT_ONLINE if online else config.EVENT_OFFLINE))
        return events

    def reset(self, now: datetime | None = None) -> list[FireEvent]:
        """Set every sensor back to NORMAL (used when the data source changes)."""
        now = now or datetime.now()
        events = []
        for state in self._sensors.values():
            if state.status != config.STATUS_NORMAL:
                events += self._transition(state, config.STATUS_NORMAL, now, hysteresis=False)
            state.online, state.flame_streak, state.calm_streak = True, 0, 0
            state.flame = state.smoke = state.temp = None
            state.score, state.temp_rate = 0.0, 0.0
            state.history.clear()
            state._temps.clear()
        self._epoch = now
        return events

    # --------------------------------------------------------------- fusion
    def _fuse(self, state: SensorState, r: SensorReading, now: datetime) -> str:
        p = self.params
        state.flame, state.smoke, state.temp = r.flame, r.smoke, r.temp
        state.flame_streak = state.flame_streak + 1 if r.flame == 1 else 0

        smoke_n = 0.0 if r.smoke is None else _clamp01((r.smoke - p.smoke_warn) / (p.smoke_fire - p.smoke_warn))
        temp_n = 0.0 if r.temp is None else _clamp01((r.temp - p.temp_warn) / (p.temp_fire - p.temp_warn))
        score = p.w_flame * (1.0 if r.flame == 1 else 0.0) + p.w_smoke * smoke_n + p.w_temp * temp_n

        # rate-of-rise: temperature climbing fast is a classic early fire sign
        state.temp_rate = 0.0
        if r.temp is not None:
            ts = now.timestamp()
            state._temps.append((ts, r.temp))
            while state._temps and ts - state._temps[0][0] > p.rate_window_s:
                state._temps.popleft()
            if len(state._temps) >= 3 and ts - state._temps[0][0] >= p.rate_min_span_s:
                slope = _slope_per_minute(state._temps)
                state.temp_rate = slope or 0.0
                if state.temp_rate >= p.rate_threshold:
                    score += p.rate_bonus
        state.score = round(min(score, 1.0), 4)

        if (state.score >= p.fire_score or state.flame_streak >= p.flame_confirm
                or (r.temp is not None and r.temp >= p.temp_hard)):
            return config.STATUS_FIRE
        if state.score >= p.warn_score:
            return config.STATUS_WARNING
        return config.STATUS_NORMAL

    def _transition(self, state: SensorState, candidate: str, now: datetime, hysteresis: bool) -> list[FireEvent]:
        """Move to ``candidate``: up at once, down only after enough calm samples."""
        current = state.status
        if candidate == current:
            state.calm_streak = 0
            return []
        if hysteresis and _RANK[candidate] < _RANK[current]:
            state.calm_streak += 1
            if state.calm_streak < self.params.clear_confirm:
                return []
        state.calm_streak = 0
        state.status = candidate
        state.last_updated = now
        if candidate == config.STATUS_FIRE:
            kind = config.EVENT_FIRE
        elif current == config.STATUS_FIRE:
            kind = config.EVENT_CLEARED
        elif candidate == config.STATUS_WARNING:
            kind = config.EVENT_WARNING
        else:
            kind = config.EVENT_WARNING_CLEARED
        return [self._event(state, now, kind)]

    def _event(self, state: SensorState, now: datetime, kind: str) -> FireEvent:
        return FireEvent(
            timestamp=now,
            sensor_id=state.sensor_id,
            room_id=state.room_id,
            room_name=self._room_names.get(state.room_id, state.room_id),
            event=kind,
        )

    # -------------------------------------------------------------- queries
    @property
    def sensors(self) -> list[SensorState]:
        return list(self._sensors.values())

    def active_fires(self) -> list[SensorState]:
        return [s for s in self._sensors.values() if s.is_fire]

    def active_warnings(self) -> list[SensorState]:
        return [s for s in self._sensors.values() if s.is_warning]

    def offline_sensors(self) -> list[SensorState]:
        return [s for s in self._sensors.values() if not s.online]

    def fire_room_ids(self) -> list[str]:
        """Unique room ids that currently have a fire (order preserved)."""
        return list(dict.fromkeys(s.room_id for s in self.active_fires()))
