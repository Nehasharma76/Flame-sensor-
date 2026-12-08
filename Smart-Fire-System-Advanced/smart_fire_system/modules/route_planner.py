"""Evacuation route planning.

Two planners live here:

1. **BFS** (:func:`find_evacuation_route`) - the building as an *unweighted* graph; finds the
   path with the FEWEST doors. Used when no fire-spread forecast is available.
2. **Time-aware Dijkstra** (:func:`find_safe_route`) - every connection has a walking time
   (distance / walking speed). The planner finds the FASTEST route and only walks through a
   place if the evacuee gets there at least ``SAFETY_MARGIN_S`` seconds BEFORE the predicted
   fire arrival (see ``fire_spread.py``). Because arriving earlier is never worse, Dijkstra
   stays optimal under these time windows. If no such route exists the planner falls back
   to the fastest route that merely avoids blocked places and flags it as ``risky``.

Important wording: the result is a "Recommended available evacuation route based
on detected fire zones" - it is NOT a guaranteed-safe or certified route.
"""
from __future__ import annotations

import heapq
import math
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Iterable, Mapping

import config
from modules.building import Building

REASON_FIRE = "FIRE"
REASON_MANUAL = "MANUAL"

STATUS_NORMAL = "NORMAL"          # no fire -> no route required
STATUS_ROUTE_FOUND = "ROUTE_FOUND"
STATUS_PARTIAL = "PARTIAL"        # some start points have a route, some do not
STATUS_NO_ROUTE = "NO_ROUTE"


@dataclass(frozen=True)
class RouteResult:
    """Route from one start node to the nearest available exit."""

    origin_id: str
    path: tuple[str, ...] = ()
    exit_id: str | None = None
    distance_m: float = 0.0          # walking distance (time-aware planner only)
    time_s: float = 0.0              # walking time    (time-aware planner only)
    risky: bool = False              # True: fire may reach part of the route before you do
    algorithm: str = "BFS"

    @property
    def found(self) -> bool:
        return bool(self.path)

    @property
    def steps(self) -> int:
        return max(len(self.path) - 1, 0)


@dataclass
class EvacuationPlan:
    """Everything the dashboard needs to know about the current situation."""

    fire_room_ids: list[str] = field(default_factory=list)
    blocked: dict[str, str] = field(default_factory=dict)   # node id -> REASON_*
    available_exits: list[str] = field(default_factory=list)
    routes: list[RouteResult] = field(default_factory=list)
    spread: dict[str, float] = field(default_factory=dict)   # node id -> predicted fire arrival (s)
    horizon_s: float = 0.0

    @property
    def at_risk(self) -> dict[str, float]:
        """Places the fire is predicted to reach within the forecast horizon."""
        return {n: t for n, t in self.spread.items()
                if 0 < t <= self.horizon_s and n not in self.blocked}

    @property
    def status(self) -> str:
        if not self.routes:
            return STATUS_NORMAL
        found = [r.found for r in self.routes]
        if all(found):
            return STATUS_ROUTE_FOUND
        if not any(found):
            return STATUS_NO_ROUTE
        return STATUS_PARTIAL

    @property
    def recommended_exit_ids(self) -> list[str]:
        return list(dict.fromkeys(r.exit_id for r in self.routes if r.exit_id))

    @property
    def route_node_ids(self) -> set[str]:
        return {n for r in self.routes for n in r.path}


def find_evacuation_route(building: Building, start: str, blocked: Iterable[str]) -> RouteResult:
    """BFS from ``start`` to the nearest available exit, never entering blocked nodes.

    * ``start`` itself is allowed even if it is blocked - the people who are
      IN the burning room must be able to leave it.
    * An exit that is blocked is not a valid goal.
    """
    blocked_set = set(blocked)
    goals = {e.id for e in building.exits if e.id not in blocked_set}
    if not goals:
        return RouteResult(origin_id=start)
    if start in goals:                       # already standing in an exit
        return RouteResult(origin_id=start, path=(start,), exit_id=start)

    parent: dict[str, str | None] = {start: None}
    queue: deque[str] = deque([start])

    while queue:
        current = queue.popleft()
        if current in goals:
            return RouteResult(origin_id=start, path=_rebuild_path(parent, current), exit_id=current)
        for neighbour in building.neighbors(current):
            if neighbour in parent or neighbour in blocked_set:
                continue                     # already seen, or blocked -> avoid
            parent[neighbour] = current
            queue.append(neighbour)

    return RouteResult(origin_id=start)      # queue empty -> no way out


def find_safe_route(
    building: Building,
    start: str,
    blocked: Iterable[str],
    arrival: Mapping[str, float],
    walk_speed: float = config.WALK_SPEED_MPS,
    margin_s: float = config.SAFETY_MARGIN_S,
) -> RouteResult:
    """Fastest route to an available exit that stays AHEAD of the predicted fire.

    ``arrival`` maps node id -> seconds until the fire reaches it (missing = never).
    The start node is always allowed (people inside the burning room must leave it).
    """
    blocked_set = set(blocked)
    goals = {e.id for e in building.exits if e.id not in blocked_set}
    algo = "TIME-AWARE DIJKSTRA"
    if not goals:
        return RouteResult(origin_id=start, algorithm=algo)
    if start in goals:
        return RouteResult(origin_id=start, path=(start,), exit_id=start, algorithm=algo)

    best = {start: 0.0}
    dist = {start: 0.0}
    parent: dict[str, str | None] = {start: None}
    heap = [(0.0, building._order[start], start)]
    while heap:
        t, _, current = heapq.heappop(heap)
        if t > best.get(current, math.inf):
            continue
        if current in goals:
            return RouteResult(origin_id=start, path=_rebuild_path(parent, current), exit_id=current,
                               distance_m=round(dist[current], 1), time_s=round(t, 1), algorithm=algo)
        for nb in building.neighbors(current):
            if nb in blocked_set:
                continue
            metres = building.distance_m(current, nb)
            nt = t + metres / walk_speed
            if nt + margin_s > arrival.get(nb, math.inf):
                continue                         # the fire would be there first
            if nt < best.get(nb, math.inf):
                best[nb], parent[nb], dist[nb] = nt, current, dist[current] + metres
                heapq.heappush(heap, (nt, building._order[nb], nb))
    return RouteResult(origin_id=start, algorithm=algo)


def _rebuild_path(parent: dict[str, str | None], goal: str) -> tuple[str, ...]:
    """Walk back from the goal to the start using the BFS parent links."""
    path = [goal]
    while parent[path[-1]] is not None:
        path.append(parent[path[-1]])  # type: ignore[arg-type]
    path.reverse()
    return tuple(path)


def plan_evacuation(
    building: Building,
    fire_room_ids: Iterable[str],
    manual_blocked: Iterable[str] = (),
    origin_override: str | None = None,
    spread: Mapping[str, float] | None = None,
    horizon_s: float = 0.0,
    walk_speed: float = config.WALK_SPEED_MPS,
) -> EvacuationPlan:
    """Build the full plan for the current fire / blockage situation.

    1. Fire rooms are marked BLOCKED.
    2. Manually blocked areas (e.g. a closed exit) are marked BLOCKED too.
    3. A route is calculated for every start point (each fire room, or the
       single room picked with ``origin_override``).

    Without ``spread`` the BFS planner is used. With ``spread`` (predicted fire arrival times)
    the time-aware planner is used and falls back to a ``risky`` route when no route can stay
    ahead of the fire.
    """
    fires = [r for r in dict.fromkeys(fire_room_ids) if r in building]

    blocked: dict[str, str] = {n: REASON_MANUAL for n in manual_blocked if n in building}
    for room in fires:
        blocked[room] = REASON_FIRE          # FIRE wins over MANUAL for the label

    plan = EvacuationPlan(
        fire_room_ids=fires,
        blocked=blocked,
        available_exits=[e.id for e in building.exits if e.id not in blocked],
        spread=dict(spread or {}),
        horizon_s=horizon_s,
    )

    if fires:                                # no fire -> no route required
        origins = [origin_override] if origin_override and origin_override in building else fires
        if spread is None:
            plan.routes = [find_evacuation_route(building, o, blocked) for o in origins]
        else:
            plan.routes = [_time_aware_route(building, o, blocked, spread, walk_speed) for o in origins]
    return plan


def _time_aware_route(building, origin, blocked, spread, walk_speed) -> RouteResult:
    route = find_safe_route(building, origin, blocked, spread, walk_speed)
    if route.found:
        return route
    fallback = find_safe_route(building, origin, blocked, {}, walk_speed)   # ignore the forecast
    return replace(fallback, risky=True) if fallback.found else fallback


def format_route(building: Building, path: Iterable[str], arrow: str = " → ") -> str:
    """'Room 103 → Corridor 1 → EXIT 1'"""
    return arrow.join(building.name(n) for n in path)
