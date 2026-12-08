"""Plotly building map.

Draws every node as a rectangle, the doors between them, and each evacuation
route as a coloured line with direction arrows.

Every state has a colour AND an icon + text label, so the map is readable
without relying on colour alone:

    🟢 NORMAL   ⚠️ WARNING   🔥 FIRE   ⛔ BLOCKED / CLOSED   ➡️ ON ROUTE   ✅ RECOMMENDED EXIT
    🚪 AVAILABLE   ⚠️ RISK (fire predicted to arrive soon)   📡 NO DATA (sensor offline)
"""
from __future__ import annotations

from typing import Sequence

import plotly.graph_objects as go

import config
from modules.building import Building, Node
from modules.fire_detection import SensorState
from modules.route_planner import REASON_FIRE, EvacuationPlan, format_route

Point = tuple[float, float]


# ------------------------------------------------------------------ geometry
def _anchor(node: Node, other: Node) -> Point:
    """Where a connection attaches to ``node`` when it links to ``other``.

    Rooms/exits use their centre. A long corridor uses the point directly
    "in front of" the other node, so doors look like they open onto the corridor.
    """
    if node.type == "corridor":
        return (min(max(other.x, node.x0), node.x1), node.y)
    return (node.x, node.y)


def _exit_point(node: Node, inside: Point, toward: Point) -> Point:
    """Point where the segment inside->toward leaves the rectangle of ``node``."""
    dx, dy = toward[0] - inside[0], toward[1] - inside[1]
    if dx == 0 and dy == 0:
        return inside
    tx = ((node.x1 if dx > 0 else node.x0) - inside[0]) / dx if dx else float("inf")
    ty = ((node.y1 if dy > 0 else node.y0) - inside[1]) / dy if dy else float("inf")
    t = min(tx, ty)
    return (inside[0] + dx * t, inside[1] + dy * t)


def door_segment(a: Node, b: Node) -> tuple[Point, Point]:
    """Short line between the edges of two connected rectangles."""
    pa, pb = _anchor(a, b), _anchor(b, a)
    return _exit_point(a, pa, pb), _exit_point(b, pb, pa)


def route_points(building: Building, path: Sequence[str]) -> list[Point]:
    """Turn a list of node ids into a polyline that follows corridors sensibly."""
    points: list[Point] = []
    for i, node_id in enumerate(path):
        node = building.node(node_id)
        if node.type == "corridor":
            entry = _anchor(node, building.node(path[i - 1])) if i > 0 else (node.x, node.y)
            leave = _anchor(node, building.node(path[i + 1])) if i < len(path) - 1 else entry
            points.append(entry)
            if leave != entry:
                points.append(leave)
        else:
            points.append((node.x, node.y))
    return points


# -------------------------------------------------------------------- styles
def _node_state(node: Node, plan: EvacuationPlan, route_nodes: set[str], sensor: SensorState | None = None) -> str:
    reason = plan.blocked.get(node.id)
    if reason == REASON_FIRE:
        return "fire"
    if reason is not None:
        return "blocked"
    if node.type == "exit":
        return "exit_recommended" if node.id in plan.recommended_exit_ids else "exit"
    if node.id in route_nodes:
        return "route"
    if sensor is not None and sensor.is_warning:
        return "warning"
    if node.id in plan.at_risk:
        return "at_risk"
    if sensor is not None and not sensor.online:
        return "offline"
    return "corridor" if node.type == "corridor" else "normal"


def _status_label(node: Node, state: str, eta: float | None = None) -> str:
    if node.type == "exit":
        return {"exit_recommended": "✅ RECOMMENDED EXIT", "exit": "🚪 AVAILABLE",
                "blocked": "⛔ CLOSED"}.get(state, "🚪 EXIT")
    if state == "at_risk":
        return f"⚠️ RISK ~{eta:.0f}s" if eta is not None else "⚠️ RISK"
    return {"fire": "🔥 FIRE", "blocked": "⛔ BLOCKED", "route": "➡️ ON ROUTE",
            "warning": "⚠️ WARNING", "offline": "📡 NO DATA",
            "normal": "🟢 NORMAL", "corridor": "🟢 NORMAL"}[state]


# ---------------------------------------------------------------- main entry
def build_map_figure(
    building: Building,
    plan: EvacuationPlan,
    sensors: Sequence[SensorState],
    height: int = 720,
) -> go.Figure:
    """Create the complete building map for the current situation."""
    fig = go.Figure()
    sensor_by_room = {s.room_id: s for s in sensors}
    route_nodes = plan.route_node_ids

    # 1) doors / connections (thin dotted lines under everything)
    xs: list[float | None] = []
    ys: list[float | None] = []
    for a_id, b_id in building.connections:
        (x0, y0), (x1, y1) = door_segment(building.node(a_id), building.node(b_id))
        xs += [x0, x1, None]
        ys += [y0, y1, None]
    fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines", hoverinfo="skip", showlegend=False,
                             line=dict(color=config.DOOR_COLOR, width=4, dash="dot")))

    # 2) rectangles, labels and hover text
    hover_x, hover_y, hover_text = [], [], []
    for node in building.nodes:
        sensor = sensor_by_room.get(node.id)
        state = _node_state(node, plan, route_nodes, sensor)
        fill, border, text_color, border_w = config.MAP_STYLES[state]
        fig.add_shape(type="rect", x0=node.x0, y0=node.y0, x1=node.x1, y1=node.y1,
                      fillcolor=fill, line=dict(color=border, width=border_w,
                                                dash={"blocked": "dash", "at_risk": "dot"}.get(state, "solid")),
                      layer="below")

        status = _status_label(node, state, plan.at_risk.get(node.id))
        label_font = dict(color=text_color, size=12)

        if node.type == "room":
            title = f"<b>{node.name.upper()}" + (f" · {sensor.sensor_id}</b>" if sensor else "</b>")
            offset = max(node.h / 2 - 0.45, 0.3)
            _label(fig, node.x, node.y + offset, title, fill, label_font)
            _label(fig, node.x, node.y - offset, f"<b>{status}</b>", fill, label_font)
        elif node.type == "exit":
            _label(fig, node.x, node.y + 0.3, f"<b>🚪 {node.name.upper()}</b>", fill, label_font)
            _label(fig, node.x, node.y - 0.3, f"<b>{status}</b>", fill, dict(color=text_color, size=11))
        else:  # corridor
            _label(fig, node.x, node.y, f"<b>{node.name.upper()} · {status}</b>", fill, label_font)

        hover = f"<b>{node.name}</b><br>Type: {node.type}<br>State: {status}"
        if sensor:
            hover += f"<br>Sensor: {sensor.sensor_id} ({sensor.status})"
            if sensor.temp is not None:
                hover += f"<br>Temperature: {sensor.temp:.1f} °C"
            if sensor.smoke is not None:
                hover += f"<br>Smoke (MQ-2): {sensor.smoke:.0f}"
            hover += f"<br>Fusion score: {sensor.score:.2f}"
        if node.id in plan.spread and plan.spread[node.id] > 0:
            hover += f"<br>Fire predicted to arrive in ~{plan.spread[node.id]:.0f} s"
        hover_x.append(node.x)
        hover_y.append(node.y)
        hover_text.append(hover)

    fig.add_trace(go.Scatter(x=hover_x, y=hover_y, mode="markers", showlegend=False,
                             marker=dict(size=40, opacity=0), hoverinfo="text", text=hover_text))

    # 3) evacuation routes (line + direction arrows)
    for i, route in enumerate(r for r in plan.routes if r.found):
        color = config.ROUTE_COLORS[i % len(config.ROUTE_COLORS)]
        dash = config.ROUTE_DASHES[i % len(config.ROUTE_DASHES)]
        pts = route_points(building, route.path)
        fig.add_trace(go.Scatter(
            x=[p[0] for p in pts], y=[p[1] for p in pts], mode="lines", hoverinfo="skip",
            name=(f"Route: {building.name(route.origin_id)} → {building.name(route.exit_id)}"
                  + (f" (~{route.time_s:.0f} s, {route.distance_m:.0f} m)" if route.time_s else "")
                  + (" ⚠️ RISKY" if route.risky else "")),
            line=dict(color=color, width=6, dash=dash)))
        for p0, p1 in zip(pts, pts[1:]):
            span = _arrow_span(building, p0, p1)
            if span is None:
                continue
            (x0, y0), (x1, y1) = p0, p1
            fig.add_annotation(
                x=x0 + (x1 - x0) * span[1], y=y0 + (y1 - y0) * span[1],
                ax=x0 + (x1 - x0) * span[0], ay=y0 + (y1 - y0) * span[0],
                xref="x", yref="y", axref="x", ayref="y", showarrow=True,
                arrowhead=2, arrowsize=1.1, arrowwidth=4, arrowcolor=color, text="")

    fig.update_layout(
        height=height,
        margin=dict(l=6, r=6, t=6, b=(8 if not any(r.found for r in plan.routes)
                                      else 30 + 20 * sum(r.found for r in plan.routes))),
        paper_bgcolor=config.MAP_BACKGROUND,
        plot_bgcolor=config.MAP_BACKGROUND,
        font=dict(family="Segoe UI, Arial, sans-serif", color="#0f172a"),
        showlegend=True,
        legend=dict(orientation="v", yanchor="top", y=-0.005, xanchor="left", x=0.0,
                    font=dict(size=11)),
        dragmode=False,
        hoverlabel=dict(bgcolor="white", font=dict(color="#0f172a")),
    )
    fig.update_xaxes(range=[0, building.canvas_width], visible=False, fixedrange=True)
    fig.update_yaxes(range=[0, building.canvas_height], visible=False, fixedrange=True)
    return fig


def _arrow_span(building: Building, p0: Point, p1: Point) -> tuple[float, float] | None:
    """Choose where (as fractions 0..1 along p0->p1) to draw the direction arrow.

    Preference 1: a stretch in the GAP between rectangles (door area), so the
    arrow never sits on top of a room label.
    Preference 2 (segments inside a corridor): the first part of the corridor stretch.
    """
    length = ((p1[0] - p0[0]) ** 2 + (p1[1] - p0[1]) ** 2) ** 0.5
    if length < 0.6:
        return None

    def longest_free_run(solid_nodes: list[Node]) -> tuple[float, float]:
        steps, best, start = 100, (0.0, 0.0), None
        for i in range(steps + 2):
            t = i / steps
            x, y = p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t
            blocked = i > steps or any(n.x0 <= x <= n.x1 and n.y0 <= y <= n.y1 for n in solid_nodes)
            if not blocked and start is None:
                start = t
            elif blocked and start is not None:
                end = (i - 1) / steps
                best = max(best, (end - start, start), key=lambda r: r[0])
                start = None
        return best  # (run length as fraction, run start fraction)

    run, start = longest_free_run(list(building.nodes))          # gap between all rectangles
    if run * length >= 0.35:
        return (start + run * 0.15, start + run * 0.85)
    run, start = longest_free_run([n for n in building.nodes if n.type != "corridor"])
    if run * length >= 0.6:                                        # travelling along a corridor
        return (start + run * 0.10, start + run * 0.35)
    return None


def _label(fig: go.Figure, x: float, y: float, text: str, bgcolor: str, font: dict) -> None:
    """A text label on a plate the same colour as its rectangle (keeps text readable over lines)."""
    fig.add_annotation(x=x, y=y, text=text, showarrow=False, font=font,
                       bgcolor=bgcolor, borderpad=1)


def route_caption(building: Building, plan: EvacuationPlan) -> list[str]:
    """Plain-text route descriptions (used for accessibility captions/tests)."""
    return [format_route(building, r.path) for r in plan.routes if r.found]
