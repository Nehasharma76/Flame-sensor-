"""Building model.

Loads ``data/building.json`` and exposes it as

* a list of :class:`Node` objects (rooms, corridors, exits) with map coordinates, and
* a NetworkX graph whose edges are the physical connections (doors / openings).

Nothing about the building is hard-coded in Python: edit the JSON file to change it.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

import networkx as nx

NODE_TYPES = ("room", "corridor", "exit")


class BuildingConfigError(ValueError):
    """Raised when building.json (or the sensor mapping) is invalid."""


@dataclass(frozen=True)
class Node:
    """One place in the building, drawn as a rectangle centred on (x, y)."""

    id: str
    name: str
    type: str  # "room" | "corridor" | "exit"
    x: float
    y: float
    w: float
    h: float

    @property
    def x0(self) -> float:
        return self.x - self.w / 2

    @property
    def x1(self) -> float:
        return self.x + self.w / 2

    @property
    def y0(self) -> float:
        return self.y - self.h / 2

    @property
    def y1(self) -> float:
        return self.y + self.h / 2


class Building:
    """The building as a list of nodes plus an undirected connection graph."""

    def __init__(
        self,
        title: str,
        nodes: list[Node],
        connections: list[tuple[str, str]],
        canvas_width: float,
        canvas_height: float,
        metres_per_unit: float = 2.5,
    ) -> None:
        self.title = title
        self.metres_per_unit = metres_per_unit      # real-world size of one map unit
        self.canvas_width = canvas_width
        self.canvas_height = canvas_height
        self.nodes = nodes
        self.connections = connections

        self._by_id = {n.id: n for n in nodes}
        # JSON order is used to break ties in BFS so results are deterministic.
        self._order = {n.id: i for i, n in enumerate(nodes)}
        self.graph = self._build_graph()
        self._validate()

    # ------------------------------------------------------------------ build
    def _build_graph(self) -> nx.Graph:
        graph = nx.Graph()
        for node in self.nodes:
            graph.add_node(node.id, type=node.type, name=node.name)
        for a, b in self.connections:
            if a not in self._by_id or b not in self._by_id:
                raise BuildingConfigError(f"Connection ({a!r}, {b!r}) uses an unknown node id.")
            graph.add_edge(a, b)
        return graph

    def _validate(self) -> None:
        if len(self._by_id) != len(self.nodes):
            raise BuildingConfigError("Duplicate node ids found in building.json.")
        for node in self.nodes:
            if node.type not in NODE_TYPES:
                raise BuildingConfigError(
                    f"Node {node.id!r} has invalid type {node.type!r}; use one of {NODE_TYPES}."
                )
        if not self.exits:
            raise BuildingConfigError("The building needs at least one node of type 'exit'.")

    # ------------------------------------------------------------- loading
    @classmethod
    def from_json(cls, path: str | Path) -> "Building":
        """Read a building description from a JSON file."""
        path = Path(path)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise BuildingConfigError(f"Building file not found: {path}") from exc
        except json.JSONDecodeError as exc:
            raise BuildingConfigError(f"Building file is not valid JSON: {exc}") from exc

        try:
            nodes = [
                Node(
                    id=str(n["id"]),
                    name=str(n["name"]),
                    type=str(n["type"]),
                    x=float(n["x"]),
                    y=float(n["y"]),
                    w=float(n["w"]),
                    h=float(n["h"]),
                )
                for n in raw["nodes"]
            ]
            connections = [(str(a), str(b)) for a, b in raw["connections"]]
            canvas = raw.get("canvas", {})
            return cls(
                title=str(raw.get("name", "Building")),
                nodes=nodes,
                connections=connections,
                canvas_width=float(canvas.get("width", 12)),
                canvas_height=float(canvas.get("height", 20)),
                metres_per_unit=float(raw.get("metres_per_unit", 2.5)),
            )
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, BuildingConfigError):
                raise
            raise BuildingConfigError(f"Invalid entry in building.json: {exc!r}") from exc

    # ------------------------------------------------------------- queries
    def __contains__(self, node_id: object) -> bool:
        return node_id in self._by_id

    def node(self, node_id: str) -> Node:
        return self._by_id[node_id]

    def name(self, node_id: str) -> str:
        """Human-readable name, e.g. 'Room 103'. Falls back to the id."""
        node = self._by_id.get(node_id)
        return node.name if node else node_id

    @property
    def rooms(self) -> list[Node]:
        return [n for n in self.nodes if n.type == "room"]

    @property
    def corridors(self) -> list[Node]:
        return [n for n in self.nodes if n.type == "corridor"]

    @property
    def exits(self) -> list[Node]:
        return [n for n in self.nodes if n.type == "exit"]

    def distance_m(self, a: str, b: str) -> float:
        """Walking distance in metres between the centres of two connected places."""
        na, nb = self._by_id[a], self._by_id[b]
        return math.hypot(na.x - nb.x, na.y - nb.y) * self.metres_per_unit

    def neighbors(self, node_id: str) -> list[str]:
        """Connected nodes in a stable (JSON) order."""
        return sorted(self.graph.neighbors(node_id), key=self._order.__getitem__)


def validate_sensor_map(building: Building, sensor_map: Mapping[str, str]) -> None:
    """Make sure every sensor points at an existing *room* in the building."""
    for sensor_id, room_id in sensor_map.items():
        if room_id not in building:
            raise BuildingConfigError(
                f"Sensor {sensor_id} is mapped to {room_id!r}, which is not in building.json."
            )
        if building.node(room_id).type != "room":
            raise BuildingConfigError(f"Sensor {sensor_id} must be mapped to a room, not {room_id!r}.")


def known_ids(building: Building, ids: Iterable[str]) -> list[str]:
    """Filter a list of ids down to the ones that exist in the building."""
    return [i for i in ids if i in building]
