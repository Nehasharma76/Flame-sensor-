"""Alerts and event history.

* :func:`generate_fire_alert`       - collects the facts about the current fire.
* :func:`generate_evacuation_message` - turns them into a human-readable message.

Delivery of the message (Telegram / e-mail / SMS / webhook / ESP32 siren) lives in
``notifier.py``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Sequence

import pandas as pd

import config
from modules.building import Building
from modules.fire_detection import SensorState
from modules.route_planner import (
    REASON_MANUAL,
    STATUS_NO_ROUTE,
    STATUS_NORMAL,
    EvacuationPlan,
    format_route,
)


# --------------------------------------------------------------------------
# Data structures
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class RouteSummary:
    origin_name: str
    found: bool
    exit_name: str | None
    text: str                # "Room 103 → Corridor 1 → EXIT 1" ("" when not found)
    origin_is_fire: bool
    time_s: float = 0.0      # estimated walking time (0 = not calculated)
    distance_m: float = 0.0
    risky: bool = False      # fire may reach part of the route before the evacuee


@dataclass
class FireAlert:
    active: bool
    location_names: list[str] = field(default_factory=list)
    sensor_ids: list[str] = field(default_factory=list)
    detected_at: datetime | None = None
    affected_areas: list[str] = field(default_factory=list)   # fire rooms
    other_blocked: list[str] = field(default_factory=list)    # manual blocks
    routes: list[RouteSummary] = field(default_factory=list)
    recommended_exits: list[str] = field(default_factory=list)
    route_status: str = STATUS_NORMAL
    warning_locations: list[str] = field(default_factory=list)   # early warnings (no confirmed fire)
    at_risk: list[tuple[str, float]] = field(default_factory=list)  # (place, seconds until fire)

    @property
    def is_multiple(self) -> bool:
        return len(self.location_names) > 1

    @property
    def time_text(self) -> str:
        return self.detected_at.strftime("%H:%M:%S") if self.detected_at else "--:--:--"


# --------------------------------------------------------------------------
# Generators
# --------------------------------------------------------------------------
def generate_fire_alert(
    building: Building,
    plan: EvacuationPlan,
    fire_sensors: Sequence[SensorState],
    warning_sensors: Sequence[SensorState] = (),
) -> FireAlert:
    """Collect all facts about the current situation in one object."""
    other_blocked = [
        f"{building.name(n)} (manually blocked)" for n, why in plan.blocked.items() if why == REASON_MANUAL
    ]
    warnings = list(dict.fromkeys(building.name(s.room_id) for s in warning_sensors))
    if not fire_sensors:
        return FireAlert(active=False, other_blocked=other_blocked, warning_locations=warnings)

    locations = list(dict.fromkeys(building.name(s.room_id) for s in fire_sensors))
    routes = [
        RouteSummary(
            origin_name=building.name(r.origin_id),
            found=r.found,
            exit_name=building.name(r.exit_id) if r.exit_id else None,
            text=format_route(building, r.path) if r.found else "",
            origin_is_fire=r.origin_id in plan.fire_room_ids,
            time_s=r.time_s,
            distance_m=r.distance_m,
            risky=r.risky,
        )
        for r in plan.routes
    ]
    detected = [s.last_updated for s in fire_sensors if s.last_updated]
    return FireAlert(
        active=True,
        location_names=locations,
        sensor_ids=[s.sensor_id for s in fire_sensors],
        detected_at=min(detected) if detected else None,
        affected_areas=locations,
        other_blocked=other_blocked,
        routes=routes,
        recommended_exits=[building.name(e) for e in plan.recommended_exit_ids],
        route_status=plan.status,
        warning_locations=warnings,
        at_risk=sorted(((building.name(n), t) for n, t in plan.at_risk.items()), key=lambda x: x[1]),
    )


def generate_evacuation_message(alert: FireAlert) -> str:
    """Human-readable evacuation message (plain text, ready to send anywhere)."""
    if not alert.active:
        if alert.warning_locations:
            return ("⚠️ EARLY WARNING\n\nAbnormal smoke / heat readings in "
                    + ", ".join(alert.warning_locations)
                    + ".\nFire is NOT confirmed. Please check the area.")
        return "✅ No fire detected. No evacuation required."

    names = alert.location_names
    found_routes = [r for r in alert.routes if r.found]
    lines: list[str] = []

    if alert.is_multiple:
        lines += ["🚨 MULTIPLE FIRE ALERT 🚨", "", "Fire detected in:"]
        lines += [f"- {n}" for n in names]
        lines += ["", "Affected zones should be avoided.", ""]
    else:
        lines += ["🚨 FIRE ALERT 🚨", "", f"Fire detected in {names[0]}.", ""]

    if not found_routes:
        if not alert.is_multiple:
            lines += [f"Please avoid {names[0]}.", ""]
        lines += [
            "⚠️ NO AVAILABLE ROUTE FOUND",
            "",
            "All currently modeled routes to the exits",
            "are blocked.",
        ]
        return "\n".join(lines)

    exits = alert.recommended_exits
    if alert.is_multiple:
        lines += ["Recommended available exit:" if len(exits) == 1 else "Recommended available exits:"]
        lines += [", ".join(exits), "", "Routes:"]
        for r in alert.routes:
            lines.append(f"- {r.text}{_eta(r)}" if r.found else f"- {r.origin_name}: no available route found")
        lines += ["", "Route availability has been calculated", "based on the current detected fire zones."]
    else:
        route = found_routes[0]
        lines += [
            f"Please avoid {names[0]} and follow the",
            "recommended available evacuation route.",
            "",
            f"Recommended Exit: {route.exit_name}",
            "",
            "Route:" if route.origin_is_fire else f"Route from {route.origin_name}:",
            route.text,
        ]
        if route.time_s:
            lines += ["", f"Estimated time to exit: ~{route.time_s:.0f} s ({route.distance_m:.0f} m)"]
    if any(r.risky for r in found_routes):
        lines += ["", "⚠️ Fire may reach part of this route soon - move quickly."]
    if alert.at_risk:
        lines += ["", "Fire may spread to:"]
        lines += [f"- {name} in ~{t:.0f} s" for name, t in alert.at_risk[:4]]
    return "\n".join(lines)


def _eta(route: RouteSummary) -> str:
    return f" (~{route.time_s:.0f} s)" if route.time_s else ""


# --------------------------------------------------------------------------
# Event history
# --------------------------------------------------------------------------
def events_to_dataframe(events: list[dict]) -> pd.DataFrame:
    """Event log (list of dicts, oldest first) -> table with newest event on top."""
    columns = ["Time", "Sensor", "Location", "Event"]
    if not events:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(events[::-1])[columns]
