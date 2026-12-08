"""Fire-spread prediction.

A deliberately simple, explainable model: fire travels through the same connections
(doors / openings) that people use. Entering a neighbouring place takes a fixed time that
depends on its type (``config.SPREAD_SECONDS``: corridors are quicker than rooms because
they are open and carry smoke/hot gas). Exits never "burn" in the model.

This is a multi-source Dijkstra: every burning room starts at t = 0, and the result maps each
place to the number of seconds until the fire is predicted to reach it.

It is a teaching model, NOT a physical fire simulation - real spread depends on fuel load,
ventilation, doors and sprinklers.
"""
from __future__ import annotations

import heapq
import math
from typing import Iterable, Mapping

import config
from modules.building import Building


def predict_fire_arrival(
    building: Building,
    fire_room_ids: Iterable[str],
    spread_seconds: Mapping[str, float] | None = None,
) -> dict[str, float]:
    """Seconds until the fire is predicted to reach each place (burning rooms = 0).

    Places the fire cannot reach (exits) are absent from the result.
    """
    cost = dict(spread_seconds or config.SPREAD_SECONDS)
    sources = [r for r in dict.fromkeys(fire_room_ids) if r in building]
    arrival: dict[str, float] = {s: 0.0 for s in sources}
    heap = [(0.0, building._order[s], s) for s in sources]
    heapq.heapify(heap)
    while heap:
        t, _, node = heapq.heappop(heap)
        if t > arrival.get(node, math.inf):
            continue
        for nb in building.neighbors(node):
            step = cost.get(building.node(nb).type)
            if step is None:                       # e.g. exits: fire does not spread there
                continue
            nt = t + step
            if nt < arrival.get(nb, math.inf):
                arrival[nb] = nt
                heapq.heappush(heap, (nt, building._order[nb], nb))
    return arrival


def at_risk_places(arrival: Mapping[str, float], horizon_s: float) -> dict[str, float]:
    """Places (not yet burning) the fire may reach within ``horizon_s`` seconds."""
    return {n: t for n, t in arrival.items() if 0 < t <= horizon_s}
