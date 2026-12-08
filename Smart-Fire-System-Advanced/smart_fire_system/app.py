"""Smart Fire Detection, Fire Localization and Evacuation Route System  (v2 - advanced).

Run with:   streamlit run app.py

This file only describes the PAGE: sidebar controls, layout and the glue between
modules. The real work happens in modules/.

Data flow on every refresh:
    data source (simulator OR Arduino)   ->  read_sensor_data()
        -> FireDetector.update()         -> multi-sensor FUSION per room (NORMAL / WARNING / FIRE)
        -> predict_fire_arrival()        -> when will the fire reach each place?
        -> plan_evacuation()             -> blocked areas + TIME-AWARE routes that stay ahead of the fire
        -> generate_fire_alert()         -> alert facts + evacuation message
        -> AlertManager.process()        -> Telegram / e-mail / SMS / webhook / ESP32 siren
        -> EventStore (SQLite)           -> persistent history, CSV export
        -> map / alert panel / sensor cards / analytics / event log
"""
from __future__ import annotations

from datetime import datetime

import streamlit as st

import config
from modules.alerts import generate_evacuation_message, generate_fire_alert
from modules.analytics import alarm_wav, score_overview_figure, sensor_history_figure
from modules.building import Building, BuildingConfigError, validate_sensor_map
from modules.fire_detection import FireDetector, FireEvent
from modules.fire_spread import predict_fire_arrival
from modules.map_view import build_map_figure
from modules.notifier import AlertManager, channels_from_env
from modules.route_planner import plan_evacuation
from modules.serial_reader import ArduinoSerialReader, SerialConnectionError, list_serial_ports
from modules.simulator import SCENARIOS, Scenario, SensorSimulator
from modules.storage import EventStore
from modules.ui_components import (
    inject_css,
    legend_html,
    render_alert_panel,
    render_header,
    render_sensor_grid,
)

st.set_page_config(
    page_title=config.APP_TITLE,
    page_icon="🔥",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ==========================================================================
# Loading + session state
# ==========================================================================
@st.cache_resource(show_spinner=False)
def _load_building(path: str, modified_time: float) -> Building:
    """Cached per file-modification time, so editing building.json is picked up."""
    return Building.from_json(path)


@st.cache_resource(show_spinner=False)
def _get_store() -> EventStore:
    return EventStore(config.DB_FILE)


def get_building() -> Building:
    try:
        building = _load_building(str(config.BUILDING_FILE), config.BUILDING_FILE.stat().st_mtime)
        validate_sensor_map(building, config.SENSOR_MAP)
        return building
    except (BuildingConfigError, OSError) as exc:
        st.error(f"Cannot load the building configuration: {exc}")
        st.stop()


def init_state(building: Building) -> None:
    """Create everything that must survive Streamlit re-runs (once per browser session)."""
    ss = st.session_state
    if "detector" not in ss:
        ss.detector = FireDetector(config.SENSOR_MAP, {r.id: r.name for r in building.rooms})
        ss.simulator = SensorSimulator(config.SENSOR_MAP)
        ss.serial_reader = None
        ss.serial_error = None
        ss.store = _get_store()
        ss.alerts = AlertManager()
        ss.channels = channels_from_env()
        ss.active_mode = config.MODE_SIMULATION
        ss.prev_blocked = []
        ss.active_scenario = None
        ss.last_reading_log = datetime.min
    ss.setdefault("mode", config.MODE_SIMULATION)
    ss.setdefault("blocked_nodes", [])
    ss.setdefault("route_origin", config.ROUTE_ORIGIN_DEFAULT)
    ss.setdefault("sim_sensor", next(iter(config.SENSOR_MAP)))
    ss.setdefault("use_spread", True)
    ss.setdefault("horizon_s", config.DEFAULT_HORIZON_S)
    ss.setdefault("walk_speed", config.WALK_SPEED_MPS)
    ss.setdefault("audible", True)
    ss.setdefault("refresh_s", 1)


# ==========================================================================
# Event log helpers (every event goes into the SQLite store)
# ==========================================================================
def _log(timestamp: datetime, sensor: str, location: str, event: str) -> None:
    st.session_state.store.add_event(timestamp, sensor, location, event)


def _log_events(events: list[FireEvent]) -> None:
    for ev in events:
        _log(ev.timestamp, ev.sensor_id, ev.room_name, ev.event)


def _log_block_changes(building: Building, now: datetime) -> None:
    ss = st.session_state
    current, previous = set(ss.blocked_nodes), set(ss.prev_blocked)
    for node_id in sorted(current - previous):
        _log(now, "—", building.name(node_id), config.EVENT_BLOCKED)
    for node_id in sorted(previous - current):
        _log(now, "—", building.name(node_id), config.EVENT_UNBLOCKED)
    ss.prev_blocked = list(current)


# ==========================================================================
# Button callbacks (they run BEFORE the page is redrawn, so state is fresh)
# ==========================================================================
def _trigger_fire() -> None:
    st.session_state.simulator.trigger_fire(st.session_state.sim_sensor)
    st.session_state.active_scenario = None


def _cooking_smoke() -> None:
    st.session_state.simulator.trigger_cooking_smoke(st.session_state.sim_sensor)
    st.session_state.active_scenario = None


def _flame_glitch() -> None:
    st.session_state.simulator.trigger_flame_glitch(st.session_state.sim_sensor)
    st.session_state.active_scenario = None


def _clear_fire() -> None:
    st.session_state.simulator.clear_fire(st.session_state.sim_sensor)
    st.session_state.active_scenario = None


def _clear_all_fires() -> None:
    st.session_state.simulator.clear_all()
    st.session_state.active_scenario = None


def _apply_scenario(scenario: Scenario) -> None:
    ss = st.session_state
    ss.simulator.apply_scenario(scenario)
    _log_events(ss.detector.reset(datetime.now()))      # clean slate for a clear demo
    ss.blocked_nodes = list(scenario.blocked_nodes)
    ss.route_origin = config.ROUTE_ORIGIN_DEFAULT
    ss.active_scenario = scenario


def _clear_history() -> None:
    st.session_state.store.clear_events()


def _send_test_alert() -> None:
    st.session_state.alerts.send_test(st.session_state.channels)


def _connect_serial() -> None:
    ss = st.session_state
    if ss.serial_reader is not None:
        ss.serial_reader.close()
    reader = ArduinoSerialReader(ss.serial_port.strip(), int(ss.serial_baud))
    try:
        reader.connect()
        ss.serial_reader = reader
        ss.serial_error = None
    except SerialConnectionError as exc:
        ss.serial_reader = None
        ss.serial_error = str(exc)


def _disconnect_serial() -> None:
    ss = st.session_state
    if ss.serial_reader is not None:
        ss.serial_reader.close()
    ss.serial_reader = None
    ss.serial_error = None


# ==========================================================================
# Sidebar
# ==========================================================================
def render_sidebar(building: Building) -> None:
    ss = st.session_state
    with st.sidebar:
        st.header("Controls")
        st.radio("Data source", [config.MODE_SIMULATION, config.MODE_SERIAL], key="mode")
        st.divider()

        if ss.mode == config.MODE_SIMULATION:
            _sidebar_simulation(building)
        else:
            _sidebar_serial()

        st.divider()
        st.subheader("Building conditions")
        st.multiselect(
            "Manually blocked areas / exits",
            options=[n.id for n in building.nodes],
            format_func=building.name,
            key="blocked_nodes",
            help="What-if tool: mark an exit, corridor or room as unavailable. "
                 "The route planner will avoid it.",
        )
        rooms = [config.ROUTE_ORIGIN_DEFAULT] + [r.id for r in building.rooms]
        st.selectbox(
            "Route start point",
            options=rooms,
            format_func=lambda r: "Each fire zone (default)" if r == config.ROUTE_ORIGIN_DEFAULT
            else f"From {building.name(r)}",
            key="route_origin",
            help="Default: a route is calculated from every room that is on fire. "
                 "Pick a room to see how people in that room would leave.",
        )

        st.divider()
        st.subheader("Advanced")
        st.checkbox("Fire-spread prediction + time-aware routing", key="use_spread",
                    help="ON: routes must stay ahead of the predicted fire (Dijkstra with walking "
                         "times). OFF: plain shortest path (BFS).")
        st.slider("Forecast horizon (s)", 15, config.MAX_HORIZON_S, step=15, key="horizon_s",
                  help="The map marks places the fire is predicted to reach within this time.",
                  disabled=not ss.use_spread)
        st.slider("Walking speed (m/s)", 0.5, 2.0, step=0.1, key="walk_speed",
                  help="Slower for crowds, elderly people or smoke-filled corridors.")
        st.checkbox("Audible alarm on new fire", key="audible")
        st.selectbox("Live refresh (seconds)", [1, 2, 5], key="refresh_s")

        _sidebar_alert_delivery()
        st.divider()
        st.caption(config.DISCLAIMER)


def _sidebar_simulation(building: Building) -> None:
    ss = st.session_state
    st.subheader("Simulation")
    st.selectbox(
        "Select sensor",
        options=list(config.SENSOR_MAP),
        format_func=lambda s: f"{s} → {building.name(config.SENSOR_MAP[s])}",
        key="sim_sensor",
    )
    mode = ss.simulator.mode(ss.sim_sensor)
    st.markdown("**Simulated condition:** " + {"idle": "🟢 normal", "fire": "🔥 growing fire",
                                               "smoke": "💨 cooking smoke", "glitch": "☀️ flame glitch"}[mode])
    c1, c2 = st.columns(2)
    c1.button("Trigger Fire", on_click=_trigger_fire, type="primary", width="stretch",
              help="A fire that GROWS: you will see WARNING first, then FIRE.")
    c2.button("Clear", on_click=_clear_fire, width="stretch")
    c3, c4 = st.columns(2)
    c3.button("Cooking smoke", on_click=_cooking_smoke, width="stretch",
              help="False alarm: smoke only. Fusion must NOT call it a fire.")
    c4.button("Sun glare", on_click=_flame_glitch, width="stretch",
              help="False alarm: flame sensor flickers. It must NOT become a fire.")
    st.button("Clear All", on_click=_clear_all_fires, width="stretch")

    st.subheader("Demo scenarios")
    for scenario in SCENARIOS:
        st.button(scenario.title, key=f"scenario_{scenario.key}", on_click=_apply_scenario,
                  args=(scenario,), help=scenario.description, width="stretch")
    if ss.active_scenario is not None:
        st.info(f"**{ss.active_scenario.title}**\n\nExpected: {ss.active_scenario.expected}")


def _sidebar_serial() -> None:
    ss = st.session_state
    st.subheader("Arduino connection")
    ports = list_serial_ports()
    st.caption("Detected ports: " + (", ".join(ports) if ports else "none"))
    st.text_input("Serial port", value=ports[0] if ports else config.SERIAL_DEFAULT_PORT, key="serial_port")
    st.selectbox("Baud rate", config.SERIAL_BAUD_RATES,
                 index=config.SERIAL_BAUD_RATES.index(config.SERIAL_DEFAULT_BAUD), key="serial_baud")
    c1, c2 = st.columns(2)
    c1.button("Connect", on_click=_connect_serial, type="primary", width="stretch")
    c2.button("Disconnect", on_click=_disconnect_serial, width="stretch")
    if ss.serial_error:
        st.error(ss.serial_error)
    elif ss.serial_reader is not None and ss.serial_reader.is_connected:
        st.success(f"Connected to {ss.serial_reader.port}")
    st.caption("Input lines: `S3:F=1,G=640,T=71.5` (flame, smoke, °C) or legacy `S3:1` (1 = fire).")


def _sidebar_alert_delivery() -> None:
    ss = st.session_state
    with st.expander("Alert delivery"):
        for ch in ss.channels:
            if ch.name != "dashboard":
                st.markdown(f"{'🟢' if ch.configured else '⚪'} **{ch.name}** — "
                            f"{'configured' if ch.configured else 'not configured'}")
        st.caption("Set the FIRE_* environment variables (see README) and restart the app.")
        st.button("Send test alert", on_click=_send_test_alert, width="stretch")
        recent = ss.alerts.recent(6)
        if recent:
            st.dataframe([{"Time": r.timestamp.strftime("%H:%M:%S"), "Channel": r.channel,
                           "Result": r.status, "Detail": r.detail} for r in recent], hide_index=True)


# ==========================================================================
# Main dashboard  (a function so it can auto-refresh)
# ==========================================================================
def _style_events(df):
    palette = {config.EVENT_FIRE: "background-color: rgba(220,38,38,.25)",
               config.EVENT_WARNING: "background-color: rgba(245,158,11,.22)",
               config.EVENT_OFFLINE: "background-color: rgba(107,114,128,.25)",
               config.EVENT_BLOCKED: "background-color: rgba(245,158,11,.25)",
               config.EVENT_ALERT: "background-color: rgba(59,130,246,.22)"}

    def row_style(row):
        return [palette.get(row["Event"], palette.get(str(row["Event"]).split(" (")[0], ""))] * len(row)
    return df.style.apply(row_style, axis=1)


def render_dashboard() -> None:
    ss = st.session_state
    building = get_building()
    now = datetime.now()
    room_names = {r.id: r.name for r in building.rooms}

    # --- 1. read the data source --------------------------------------------------
    if ss.active_mode != ss.mode:                       # data source was switched
        _log_events(ss.detector.reset(now))
        ss.active_mode = ss.mode
    serial_ready = ss.serial_reader is not None and ss.serial_reader.is_connected
    source = ss.simulator if ss.mode == config.MODE_SIMULATION else ss.serial_reader
    readings = source.read_sensor_data() if source is not None else {}

    # --- 2. fusion, spread prediction, routing, alert ---------------------------
    events = ss.detector.update(readings, now)
    if ss.mode == config.MODE_SERIAL:
        events += ss.detector.apply_staleness(getattr(source, "last_seen", None), now)
    _log_events(events)
    _log_block_changes(building, now)
    new_fire = any(ev.event == config.EVENT_FIRE for ev in events)

    fire_rooms = ss.detector.fire_room_ids()
    origin = None if ss.route_origin == config.ROUTE_ORIGIN_DEFAULT else ss.route_origin
    spread = predict_fire_arrival(building, fire_rooms) if ss.use_spread else None
    plan = plan_evacuation(building, fire_rooms, ss.blocked_nodes, origin, spread=spread,
                           horizon_s=ss.horizon_s if ss.use_spread else 0.0, walk_speed=ss.walk_speed)
    fire_sensors = ss.detector.active_fires()
    warning_sensors = ss.detector.active_warnings()
    alert = generate_fire_alert(building, plan, fire_sensors, warning_sensors)
    message = generate_evacuation_message(alert)

    reason = ss.alerts.process(alert, message, ss.channels, now)
    if reason:
        where = ", ".join(alert.location_names) or "all zones"
        _log(now, "—", where, f"{config.EVENT_ALERT} ({reason})")

    if (now - ss.last_reading_log).total_seconds() >= config.READING_LOG_INTERVAL_S:
        ss.store.add_readings(now, ss.detector.sensors, room_names)
        ss.last_reading_log = now

    # --- 3. status row ----------------------------------------------------------
    online = ss.mode == config.MODE_SIMULATION or serial_ready
    offline = ss.detector.offline_sensors()
    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("System", "ONLINE" if online else "OFFLINE")
    c2.metric("Sensors online", f"{len(ss.detector.sensors) - len(offline)} / {len(ss.detector.sensors)}")
    c3.metric("Early warnings", len(warning_sensors))
    c4.metric("Active fires", len(fire_sensors))
    c5.metric("Available exits", f"{len(plan.available_exits)} of {len(building.exits)}")
    c6.metric("Blocked areas", len(plan.blocked))
    st.caption(f"Mode: {ss.mode} · last update {now.strftime('%H:%M:%S')} · "
               f"routing: {'time-aware (Dijkstra + fire-spread forecast)' if ss.use_spread else 'shortest path (BFS)'}")

    if ss.mode == config.MODE_SERIAL and not serial_ready:
        st.warning("Arduino Serial Mode: not connected. Use the sidebar to connect, "
                   "or switch back to Simulation Mode.")
    if ss.serial_reader is not None and ss.serial_reader.last_error:
        st.error(ss.serial_reader.last_error)
    if offline:
        st.warning("📡 Sensors not reporting: " + ", ".join(s.sensor_id for s in offline))
    if ss.detector.unknown_sensors:
        st.warning("Ignored readings from unmapped sensors: " + ", ".join(sorted(ss.detector.unknown_sensors)))
    if new_fire and ss.audible:
        st.audio(alarm_wav(), format="audio/wav", autoplay=True)

    tab_live, tab_analytics, tab_history, tab_help = st.tabs(
        ["🗺️ Live dashboard", "📈 Sensor analytics", "🗂️ History & export", "ℹ️ How it works"])

    # --- 4. live dashboard: map | alert panel + sensor cards ---------------------
    with tab_live:
        left, right = st.columns([3, 2], gap="large")
        with left:
            st.subheader("Building Map")
            st.plotly_chart(build_map_figure(building, plan, ss.detector.sensors),
                            config={"displayModeBar": False}, key="map")
            st.markdown(legend_html(), unsafe_allow_html=True)
        with right:
            st.subheader("Fire Alert / Evacuation Information")
            render_alert_panel(alert, message)
        st.subheader("Sensor Status")
        render_sensor_grid(building, ss.detector.sensors)

    # --- 5. analytics ---------------------------------------------------------------
    with tab_analytics:
        st.subheader("Fusion score of every room")
        st.plotly_chart(score_overview_figure(ss.detector.sensors, ss.detector.params), key="overview")
        st.selectbox("Sensor node", list(config.SENSOR_MAP), key="analytics_sensor",
                     format_func=lambda s: f"{s} → {building.name(config.SENSOR_MAP[s])}")
        node = next(s for s in ss.detector.sensors if s.sensor_id == ss.analytics_sensor)
        if len(node.history) < 2:
            st.info("Collecting data… the chart fills in as readings arrive.")
        else:
            st.plotly_chart(sensor_history_figure(node, ss.detector.params), key="history")
        st.caption("Dotted lines: amber = warning threshold, red = fire threshold.")

    # --- 6. history + export -------------------------------------------------------
    with tab_history:
        st.subheader("Event history (stored in SQLite - survives restarts)")
        events_df = ss.store.events(300)
        if events_df.empty:
            st.info("No events yet. Trigger a fire from the sidebar to see events appear here.")
        else:
            st.dataframe(_style_events(events_df), hide_index=True, height=min(420, 45 + 35 * len(events_df)))
        counts = ss.store.counts()
        st.caption(f"Stored: {counts['events']} events · {counts['readings']} sensor snapshots")
        d1, d2, d3 = st.columns(3)
        d1.download_button("⬇️ Events (CSV)", events_df.to_csv(index=False), "fire_events.csv",
                           "text/csv", disabled=events_df.empty, width="stretch")
        d2.download_button("⬇️ Sensor readings (CSV)", ss.store.readings(limit=5000).to_csv(index=False),
                           "sensor_readings.csv", "text/csv", disabled=counts["readings"] == 0, width="stretch")
        d3.button("Clear Event History", on_click=_clear_history, width="stretch")

    with tab_help:
        _render_help(ss.detector.params)

    st.caption(config.DISCLAIMER)


def _render_help(p) -> None:
    st.markdown(f"""
**Sensor fusion (per room).** Each room has a flame sensor, an MQ-2 smoke sensor and a temperature sensor.

`score = {p.w_flame:.2f}·flame + {p.w_smoke:.2f}·smoke + {p.w_temp:.2f}·temperature (+ {p.rate_bonus:.2f} if temperature rises faster than {p.rate_threshold} °C/min)`

* score ≥ **{p.warn_score}** → ⚠️ **WARNING** (early warning, fire not confirmed)
* score ≥ **{p.fire_score}** → 🔥 **FIRE**, or a flame that persists for {p.flame_confirm} samples, or ≥ {p.temp_hard:.0f} °C
* going **down** needs {p.clear_confirm} calm samples (hysteresis), so alarms do not flicker
* a sensor that stops reporting is shown **OFFLINE**; a sensor that was in FIRE **stays** in FIRE (fail-safe)

**Fire-spread prediction.** Fire is assumed to travel through the same doors people use
({config.SPREAD_SECONDS['corridor']:.0f} s per corridor, {config.SPREAD_SECONDS['room']:.0f} s per room).

**Time-aware routing.** Dijkstra finds the *fastest* walk to an open exit, but may only enter a place if
the evacuee arrives at least {config.SAFETY_MARGIN_S:.0f} s *before* the predicted fire. If no such route exists the
fastest route is shown with a ⚠️ risk warning.

**Try it:** press *Trigger Fire* and watch NORMAL → WARNING → FIRE. Then press *Cooking smoke* or *Sun glare*
on another sensor: the system warns but correctly refuses to call it a fire.
""")


# ==========================================================================
# Page assembly
# ==========================================================================
def main() -> None:
    building = get_building()
    init_state(building)
    inject_css()
    render_header()
    render_sidebar(building)
    st.fragment(render_dashboard, run_every=float(st.session_state.refresh_s))()


main()
