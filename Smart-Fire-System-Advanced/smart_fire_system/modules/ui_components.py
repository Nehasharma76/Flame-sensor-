"""Reusable Streamlit UI pieces: CSS, alert panel, sensor cards, map legend.

Kept out of app.py so that app.py only describes the page layout.
HTML is used for the cards because it gives finer control than st.metric;
all dynamic text is escaped.
"""
from __future__ import annotations

from html import escape
from typing import Sequence

import streamlit as st

import config
from modules.alerts import FireAlert
from modules.building import Building
from modules.fire_detection import SensorState
from modules.route_planner import STATUS_NO_ROUTE, STATUS_PARTIAL

_CSS = """
<style>
.block-container { padding-top: 1.6rem; max-width: 1500px; }
.sf-header h1 { font-size: 1.9rem; line-height: 1.15; margin: 0 0 .25rem 0; letter-spacing: .01em; }
.sf-header p  { margin: 0 0 .6rem 0; opacity: .75; font-size: .95rem; }

.sf-alert { border: 2px solid; border-radius: 10px; padding: 14px 18px; margin-bottom: 12px; }
.sf-alert.ok   { border-color: #16a34a; background: rgba(22,163,74,.10); }
.sf-alert.fire { border-color: #dc2626; background: rgba(220,38,38,.12); }
.sf-alert-title { font-size: 1.35rem; font-weight: 800; margin-bottom: 8px; }
.sf-row { margin: 2px 0; }
.sf-row b { display: inline-block; min-width: 88px; }
.sf-sec { font-weight: 700; margin: 12px 0 4px 0; }
.sf-route { font-size: 1.05rem; font-weight: 700; padding: 6px 10px; margin: 3px 0;
            border-left: 5px solid #1d4ed8; background: rgba(29,78,216,.12); border-radius: 4px; }
.sf-noroute { font-weight: 700; padding: 8px 12px; margin: 3px 0; border-left: 5px solid #b45309;
              background: rgba(245,158,11,.18); border-radius: 4px; }
.sf-message { font-family: Consolas, "Courier New", monospace; font-size: .92rem;
              border: 1px solid rgba(128,128,128,.4); border-radius: 8px; padding: 12px 14px;
              background: rgba(128,128,128,.08); }

.sf-card { border: 1px solid rgba(128,128,128,.35); border-left-width: 6px; border-radius: 8px;
           padding: 8px 12px; margin-bottom: 10px; background: rgba(128,128,128,.07); }
.sf-card.normal { border-left-color: #16a34a; }
.sf-card.fire   { border-left-color: #dc2626; background: rgba(220,38,38,.14); }
.sf-card.warning { border-left-color: #d97706; background: rgba(245,158,11,.16); }
.sf-card.offline { border-left-color: #6b7280; background: rgba(107,114,128,.16); }
.sf-vals  { font-size: .82rem; opacity: .85; margin-top: 2px; font-family: Consolas, "Courier New", monospace; }
.sf-bar   { height: 6px; border-radius: 3px; background: rgba(128,128,128,.25); margin-top: 5px; overflow: hidden; }
.sf-bar > div { height: 100%; }
.sf-alert.warn { border-color: #d97706; background: rgba(245,158,11,.14); }
.sf-risky { font-weight: 700; padding: 6px 10px; margin: 3px 0; border-left: 5px solid #b45309;
            background: rgba(245,158,11,.18); border-radius: 4px; }
.sf-sid   { font-weight: 800; font-size: 1.05rem; }
.sf-room  { opacity: .85; }
.sf-state { font-weight: 700; margin-top: 2px; }
.sf-time  { font-size: .78rem; opacity: .65; }

.sf-legend { font-size: .85rem; opacity: .85; margin-top: 4px; }
.sf-legend span { margin-right: 14px; white-space: nowrap; }
</style>
"""


def inject_css() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)


def render_header() -> None:
    st.markdown(
        '<div class="sf-header"><h1>🔥 SMART FIRE DETECTION &amp;<br>EVACUATION SYSTEM</h1>'
        "<p>Multi-sensor fusion · fire-spread prediction · time-aware evacuation routing · college prototype</p></div>",
        unsafe_allow_html=True,
    )


def legend_html() -> str:
    items = ["🟢 Normal", "⚠️ Early warning", "🔥 Fire detected", "⛔ Blocked / closed",
             "➡️ On recommended route", "✅ Recommended exit", "🚪 Available exit",
             "⚠️ RISK ~Ns = fire predicted to arrive", "📡 Sensor offline"]
    return '<div class="sf-legend">' + "".join(f"<span>{i}</span>" for i in items) + "</div>"


def render_alert_panel(alert: FireAlert, message: str) -> None:
    """Right-hand panel: system status / fire alert / evacuation message."""
    if not alert.active and alert.warning_locations:
        names = ", ".join(escape(n) for n in alert.warning_locations)
        st.markdown(
            '<div class="sf-alert warn"><div class="sf-alert-title">⚠️ EARLY WARNING</div>'
            f'<div class="sf-row"><b>Location:</b> {names}</div>'
            '<div class="sf-row">Abnormal smoke / heat readings.</div>'
            '<div class="sf-row"><b>Fire is NOT confirmed</b> - please check the area.</div></div>',
            unsafe_allow_html=True,
        )
        if alert.other_blocked:
            st.info("Manually blocked: " + ", ".join(alert.other_blocked))
        return

    if not alert.active:
        st.markdown(
            '<div class="sf-alert ok"><div class="sf-alert-title">🟢 SYSTEM STATUS</div>'
            '<div class="sf-row">No fire detected.</div>'
            '<div class="sf-row">All monitored zones are normal.</div>'
            '<div class="sf-row">No evacuation route required.</div></div>',
            unsafe_allow_html=True,
        )
        if alert.other_blocked:
            st.info("Manually blocked: " + ", ".join(alert.other_blocked))
        return

    e = escape
    if alert.is_multiple:
        head = '<div class="sf-alert-title">🔴 MULTIPLE FIRE LOCATIONS</div>'
        rows = "".join(
            f'<div class="sf-row">• {e(name)}</div>' for name in alert.location_names
        )
        rows += f'<div class="sf-row"><b>Sensors:</b> {e(", ".join(alert.sensor_ids))}</div>'
    else:
        head = '<div class="sf-alert-title">🔴 FIRE DETECTED</div>'
        rows = (
            f'<div class="sf-row"><b>Location:</b> {e(alert.location_names[0])}</div>'
            f'<div class="sf-row"><b>Sensor:</b> {e(alert.sensor_ids[0])}</div>'
        )
    rows += f'<div class="sf-row"><b>Time:</b> {alert.time_text}</div>'
    rows += '<div class="sf-row"><b>Status:</b> ACTIVE</div>'

    affected = ", ".join(alert.affected_areas + alert.other_blocked)
    body = f'<div class="sf-sec">Affected / blocked area</div><div class="sf-row">{e(affected)}</div>'

    body += f'<div class="sf-sec">{e(config.ROUTE_LABEL)}</div>'
    if alert.route_status == STATUS_NO_ROUTE:
        body += (
            '<div class="sf-noroute">⚠️ NO AVAILABLE ROUTE FOUND<br>'
            '<span style="font-weight:400">All currently modeled routes to the exits are blocked.</span></div>'
        )
    else:
        for r in alert.routes:
            if r.found:
                eta = f" · ~{r.time_s:.0f} s · {r.distance_m:.0f} m" if r.time_s else ""
                body += f'<div class="sf-route">{e(r.text)}<span style="font-weight:400">{eta}</span></div>'
                if r.risky:
                    body += ('<div class="sf-risky">⚠️ Fire may reach part of this route before you do '
                             '- move quickly.</div>')
            else:
                body += f'<div class="sf-noroute">⚠️ {e(r.origin_name)}: no available route found</div>'
        if alert.route_status == STATUS_PARTIAL:
            body += '<div class="sf-row">Some start points have no available route.</div>'

    if alert.at_risk:
        body += '<div class="sf-sec">Predicted fire spread</div>' + "".join(
            f'<div class="sf-row">• {e(n)} in ~{t:.0f} s</div>' for n, t in alert.at_risk[:5])
    st.markdown(f'<div class="sf-alert fire">{head}{rows}{body}</div>', unsafe_allow_html=True)
    st.markdown("**Evacuation message**")
    # <br> instead of raw newlines: Markdown would otherwise treat blank lines / "- " as its own syntax.
    message_html = e(message).replace("\n", "<br>")
    st.markdown(f'<div class="sf-message">{message_html}</div>', unsafe_allow_html=True)


def _fmt(value, spec: str, unit: str = "") -> str:
    return "—" if value is None else f"{value:{spec}}{unit}"


def render_sensor_grid(building: Building, sensors: Sequence[SensorState], columns: int = 4) -> None:
    """Grid of sensor cards: id, room, level, live values and a fusion-score bar."""
    for start in range(0, len(sensors), columns):
        cols = st.columns(columns)
        for col, sensor in zip(cols, sensors[start:start + columns]):
            if sensor.is_fire:
                css, icon, color = "fire", "🔴", "#dc2626"
            elif sensor.is_warning:
                css, icon, color = "warning", "🟠", "#d97706"
            else:
                css, icon, color = "normal", "🟢", "#16a34a"
            label = sensor.status
            if not sensor.online:
                label += " · 📡 OFFLINE"
                css = "offline" if not sensor.is_fire else css
            changed = sensor.last_updated.strftime("%H:%M:%S") if sensor.last_updated else "--:--:--"
            vals = (f"T {_fmt(sensor.temp, '.1f', '°C')} · smoke {_fmt(sensor.smoke, '.0f')} · "
                    f"flame {_fmt(sensor.flame, 'd')}")
            col.markdown(
                f'<div class="sf-card {css}"><div class="sf-sid">{escape(sensor.sensor_id)}</div>'
                f'<div class="sf-room">{escape(building.name(sensor.room_id))}</div>'
                f'<div class="sf-state">{icon} {escape(label)}</div>'
                f'<div class="sf-vals">{vals}</div>'
                f'<div class="sf-vals">score {sensor.score:.2f} · rise {sensor.temp_rate:+.0f} °C/min</div>'
                f'<div class="sf-bar"><div style="width:{min(sensor.score, 1) * 100:.0f}%;background:{color}"></div></div>'
                f'<div class="sf-time">status since {changed}</div></div>',
                unsafe_allow_html=True,
            )
