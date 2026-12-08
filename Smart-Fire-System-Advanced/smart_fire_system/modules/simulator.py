"""Fire simulator - stands in for the Arduino until the hardware is connected.

v2 simulates what the real sensors would measure, not just a 0/1 flag. Each room has a
small **physical model**: when a fire is triggered its *intensity* grows from 0 to 1 over
``SIM_GROWTH_S`` seconds and drives all three sensors:

    smoke  = ambient + rise * intensity       (MQ-2 ADC value)
    temp   = ambient + rise * intensity       (deg C)
    flame  = 1 once intensity > SIM_FLAME_ONSET

so the dashboard shows the real escalation  NORMAL -> WARNING -> FIRE.  Gaussian noise
is added, and two **false-alarm generators** let you prove the fusion logic works:

* ``cooking smoke``  - smoke only (no heat, no flame): must stay a WARNING, never a FIRE
* ``flame glitch``   - flame sensor flickers on/off (sun glare): must never become a FIRE

To make the swap to real hardware trivial, the simulator "prints" the same text protocol
as the Arduino firmware (``S3:F=1,G=640,T=71.5``) and the same parser that reads real
serial data turns it back into readings. The rest of the application only ever calls
``read_sensor_data()``.
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Callable, Iterable

import config
from modules.fire_detection import Reading
from modules.serial_reader import parse_readings

_IDLE, _FIRE, _SMOKE, _GLITCH = "idle", "fire", "smoke", "glitch"


class SensorSimulator:
    """Holds a small physical model for every sensor node."""

    def __init__(
        self,
        sensor_ids: Iterable[str],
        clock: Callable[[], float] = time.monotonic,
        seed: int | None = 7,
    ) -> None:
        self._clock = clock
        self._rng = random.Random(seed)
        self._mode: dict[str, str] = {sid: _IDLE for sid in sensor_ids}
        self._start: dict[str, float] = {}       # ignition time of each burning room
        self._reads: dict[str, int] = {sid: 0 for sid in self._mode}

    # -------------------------------------------------------------- controls
    def trigger_fire(self, sensor_id: str) -> None:
        """Start a fire that GROWS realistically (WARNING first, then FIRE)."""
        if sensor_id in self._mode:
            self._mode[sensor_id] = _FIRE
            self._start[sensor_id] = self._clock()

    def trigger_developed_fire(self, sensor_id: str) -> None:
        """Start a fire that is already fully developed (used by the demo scenarios)."""
        if sensor_id in self._mode:
            self._mode[sensor_id] = _FIRE
            self._start[sensor_id] = self._clock() - config.SIM_GROWTH_S

    def trigger_cooking_smoke(self, sensor_id: str) -> None:
        """False-alarm generator: smoke only."""
        if sensor_id in self._mode:
            self._mode[sensor_id] = _SMOKE

    def trigger_flame_glitch(self, sensor_id: str) -> None:
        """False-alarm generator: flame sensor flickers (sun glare / lighter flick)."""
        if sensor_id in self._mode:
            self._mode[sensor_id] = _GLITCH

    def clear_fire(self, sensor_id: str) -> None:
        if sensor_id in self._mode:
            self._mode[sensor_id] = _IDLE
            self._start.pop(sensor_id, None)

    def clear_all(self) -> None:
        for sensor_id in list(self._mode):
            self.clear_fire(sensor_id)

    def set_fires(self, fire_sensor_ids: Iterable[str]) -> None:
        """Make exactly these sensors report a fully developed FIRE (demo scenarios)."""
        active = set(fire_sensor_ids)
        self.clear_all()
        for sensor_id in active:
            self.trigger_developed_fire(sensor_id)

    def apply_scenario(self, scenario: "Scenario") -> None:
        self.set_fires(scenario.fire_sensors)
        for sensor_id in scenario.smoke_sensors:
            self.trigger_cooking_smoke(sensor_id)
        for sensor_id in scenario.glitch_sensors:
            self.trigger_flame_glitch(sensor_id)

    # --------------------------------------------------------------- queries
    def mode(self, sensor_id: str) -> str:
        return self._mode.get(sensor_id, _IDLE)

    def is_active(self, sensor_id: str) -> bool:
        return self.mode(sensor_id) != _IDLE

    def intensity(self, sensor_id: str) -> float:
        """Fire intensity 0..1 (0 when the room is not burning)."""
        if self._mode.get(sensor_id) != _FIRE:
            return 0.0
        return max(0.0, min(1.0, (self._clock() - self._start[sensor_id]) / config.SIM_GROWTH_S))

    # --------------------------------------------------- sensor value model
    def _values(self, sensor_id: str) -> tuple[int, float, float]:
        rng = self._rng
        mode = self._mode[sensor_id]
        self._reads[sensor_id] += 1
        flame, smoke, temp = 0, config.SIM_AMBIENT_SMOKE, config.SIM_AMBIENT_TEMP_C
        if mode == _FIRE:
            i = self.intensity(sensor_id)
            flame = 1 if i >= config.SIM_FLAME_ONSET else 0
            smoke += config.SIM_FIRE_SMOKE_RISE * i
            temp += config.SIM_FIRE_TEMP_RISE_C * i
        elif mode == _SMOKE:
            smoke = config.SIM_COOKING_SMOKE
        elif mode == _GLITCH:
            flame = self._reads[sensor_id] % 2          # 1,0,1,0,... never persists
        smoke = max(0.0, min(1023.0, smoke + rng.gauss(0, config.SIM_SMOKE_NOISE)))
        temp += rng.gauss(0, config.SIM_TEMP_NOISE_C)
        return flame, round(smoke), round(temp, 1)

    # ------------------------------------------------- Arduino-like interface
    def serial_text(self) -> str:
        """What the Arduino firmware would print, e.g. 'S3:F=1,G=640,T=71.5\\n...'."""
        lines = []
        for sid in self._mode:
            flame, smoke, temp = self._values(sid)
            lines.append(f"{sid}:F={flame},G={smoke},T={temp}\n")
        return "".join(lines)

    def read_sensor_data(self) -> dict[str, Reading]:
        return parse_readings(self.serial_text())


# --------------------------------------------------------------------------
# Predefined demo scenarios
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Scenario:
    key: str
    title: str
    description: str
    fire_sensors: tuple[str, ...] = ()
    blocked_nodes: tuple[str, ...] = ()   # manually blocked areas / exits (node ids)
    smoke_sensors: tuple[str, ...] = ()   # false alarm: smoke only
    glitch_sensors: tuple[str, ...] = ()  # false alarm: flickering flame sensor
    expected: str = ""


SCENARIOS: list[Scenario] = [
    Scenario(
        key="normal",
        title="1 · Normal",
        description="No fires, nothing blocked.",
        expected="System normal, all sensors normal, no evacuation route required.",
    ),
    Scenario(
        key="single",
        title="2 · Single fire (S3)",
        description="Sensor S3 reports a fully developed fire.",
        fire_sensors=("S3",),
        expected="Fire in Room 103 highlighted; fastest route to an exit calculated; alert generated.",
    ),
    Scenario(
        key="different",
        title="3 · Different fire (S6)",
        description="Sensor S6 reports fire - the best exit changes.",
        fire_sensors=("S6",),
        expected="Route switches to EXIT 2 because it is closer to Room 106.",
    ),
    Scenario(
        key="multiple",
        title="4 · Multiple fires (S2 + S5)",
        description="Sensors S2 and S5 report fire at the same time.",
        fire_sensors=("S2", "S5"),
        expected="Two fire locations; a separate route per fire room, each avoiding the other fire.",
    ),
    Scenario(
        key="blocked_exit",
        title="5 · Blocked exit",
        description="Fire in Room 103 while EXIT 1 is unavailable.",
        fire_sensors=("S3",),
        blocked_nodes=("EXIT_1",),
        expected="Planner falls back to EXIT 2 through the rooms on the other side.",
    ),
    Scenario(
        key="no_route",
        title="6 · No available route",
        description="Fire in Room 105 with EXIT 1 and Room 107 blocked.",
        fire_sensors=("S5",),
        blocked_nodes=("EXIT_1", "ROOM_107"),
        expected="NO AVAILABLE ROUTE FOUND - EXIT 2 is only reachable through Room 107.",
    ),
    Scenario(
        key="cooking",
        title="7 · False alarm: cooking smoke (S4)",
        description="Smoke only - no heat, no flame.",
        smoke_sensors=("S4",),
        expected="Room 104 shows an early WARNING only. Fusion refuses to call it a FIRE.",
    ),
    Scenario(
        key="glare",
        title="8 · False alarm: sun glare (S7)",
        description="Flame sensor flickers on and off.",
        glitch_sensors=("S7",),
        expected="Room 107 may show a WARNING, but the flame never persists, so it is never a FIRE.",
    ),
]
