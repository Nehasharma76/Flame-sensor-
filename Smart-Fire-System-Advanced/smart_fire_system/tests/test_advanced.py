"""Tests for the v2 features: sensor fusion, fire-spread prediction, time-aware routing,
alert delivery, persistent storage and the extended serial protocol.

Run from the project folder:   python -m unittest discover tests -v
"""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from unittest import mock

import networkx as nx

import config
from modules.alerts import generate_evacuation_message, generate_fire_alert
from modules.building import Building
from modules.fire_detection import FireDetector, FusionParams, SensorReading
from modules.fire_spread import at_risk_places, predict_fire_arrival
from modules.notifier import (
    AlertManager, DashboardChannel, EmailChannel, TelegramChannel, WebhookChannel, channels_from_env,
    dispatch_alert,
)
from modules.route_planner import find_evacuation_route, find_safe_route, format_route, plan_evacuation
from modules.serial_reader import ArduinoSerialReader, parse_readings
from modules.simulator import SensorSimulator
from modules.storage import EventStore

T0 = datetime(2026, 12, 8, 12, 0, 0)


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _building() -> Building:
    return Building.from_json(config.BUILDING_FILE)


def _detector(b=None, **params) -> FireDetector:
    b = b or _building()
    return FireDetector(config.SENSOR_MAP, {r.id: r.name for r in b.rooms}, FusionParams(**params))


def _tick(det, readings, k):
    return det.update(readings, T0 + timedelta(seconds=k))


CALM = SensorReading(0, 120, 24.0)


class FusionTests(unittest.TestCase):
    def test_calm_room_stays_normal(self):
        det = _detector()
        for k in range(20):
            self.assertEqual(_tick(det, {"S1": CALM}, k), [])
        self.assertEqual(det._sensors["S1"].status, "NORMAL")

    def test_flame_alone_needs_to_persist(self):
        det = _detector()
        ev = _tick(det, {"S1": SensorReading(1, 120, 24.0)}, 0)
        self.assertEqual([e.event for e in ev], ["WARNING"])           # not FIRE yet
        _tick(det, {"S1": SensorReading(1, 120, 24.0)}, 1)
        ev = _tick(det, {"S1": SensorReading(1, 120, 24.0)}, 2)        # 3rd consecutive sample
        self.assertEqual([e.event for e in ev], ["FIRE"])

    def test_flickering_flame_never_becomes_fire(self):
        det = _detector()
        for k in range(60):
            _tick(det, {"S1": SensorReading(k % 2, 120, 24.0)}, k)
            self.assertNotEqual(det._sensors["S1"].status, "FIRE")

    def test_flame_plus_heat_is_immediate_fire(self):
        det = _detector()
        ev = _tick(det, {"S1": SensorReading(1, 120, 68.0)}, 0)
        self.assertEqual([e.event for e in ev], ["FIRE"])

    def test_smoke_and_heat_without_flame_is_fire(self):
        det = _detector()
        ev = _tick(det, {"S1": SensorReading(0, 650, 70.0)}, 0)
        self.assertEqual(ev[0].event, "FIRE")

    def test_smoke_alone_is_only_a_warning(self):
        det = _detector()
        for k in range(30):
            _tick(det, {"S1": SensorReading(0, 1000, 24.0)}, k)
        self.assertEqual(det._sensors["S1"].status, "WARNING")

    def test_hard_temperature_limit(self):
        det = _detector()
        ev = _tick(det, {"S1": SensorReading(None, None, 85.0)}, 0)
        self.assertEqual(ev[0].event, "FIRE")

    def test_rate_of_rise_adds_score(self):
        det = _detector()
        for k in range(8):                               # +3 deg C per second = 180 deg C/min
            _tick(det, {"S1": SensorReading(0, 120, 24.0 + 3 * k)}, k)
        self.assertGreater(det._sensors["S1"].temp_rate, config.RATE_THRESHOLD_C_PER_MIN)

    def test_hysteresis_needs_calm_samples_to_clear(self):
        det = _detector()
        _tick(det, {"S1": SensorReading(1, 700, 80.0)}, 0)
        self.assertTrue(det._sensors["S1"].is_fire)
        _tick(det, {"S1": CALM}, 1)
        _tick(det, {"S1": CALM}, 2)
        self.assertTrue(det._sensors["S1"].is_fire)      # still held
        ev = _tick(det, {"S1": CALM}, 3)
        self.assertEqual(ev[0].event, "CLEARED")

    def test_faulty_values_are_ignored(self):
        det = _detector()
        _tick(det, {"S1": SensorReading(0, -1, 999.0)}, 0)    # open circuit / short
        self.assertEqual(det._sensors["S1"].status, "NORMAL")
        self.assertIsNone(det._sensors["S1"].temp)

    def test_legacy_verdict_is_trusted_immediately(self):
        det = _detector()
        self.assertEqual(_tick(det, {"S3": 1}, 0)[0].event, "FIRE")
        self.assertEqual(_tick(det, {"S3": 0}, 1)[0].event, "CLEARED")

    def test_offline_sensor_and_failsafe(self):
        det = _detector()
        _tick(det, {"S1": CALM, "S2": SensorReading(1, 700, 80.0)}, 0)
        now = T0 + timedelta(seconds=30)
        seen = {"S1": (T0 + timedelta(seconds=29)).timestamp()}   # S1 fresh, others silent
        events = det.apply_staleness(seen, now, timeout=5)
        offline = {e.sensor_id for e in events if e.event == "SENSOR OFFLINE"}
        self.assertNotIn("S1", offline)
        self.assertIn("S2", offline)
        self.assertTrue(det._sensors["S2"].is_fire)               # fail-safe: fire is NOT cleared
        back = det.apply_staleness({"S2": now.timestamp()}, now + timedelta(seconds=1), timeout=5)
        self.assertIn("S2", {e.sensor_id for e in back if e.event == "SENSOR ONLINE"})


class SimulatorTests(unittest.TestCase):
    def test_growing_fire_escalates_normal_warning_fire(self):
        clock = FakeClock()
        sim = SensorSimulator(config.SENSOR_MAP, clock=clock)
        det = _detector()
        sim.trigger_fire("S3")
        seen = []
        for k in range(40):
            clock.t = float(k)
            for e in _tick(det, sim.read_sensor_data(), k):
                if e.sensor_id == "S3":
                    seen.append(e.event)
        self.assertEqual(seen, ["WARNING", "FIRE"])

    def test_idle_building_has_no_false_alarms_for_ten_minutes(self):
        clock = FakeClock()
        sim = SensorSimulator(config.SENSOR_MAP, clock=clock)
        det = _detector()
        total = 0
        for k in range(600):
            clock.t = float(k)
            total += len(_tick(det, sim.read_sensor_data(), k))
        self.assertEqual(total, 0)

    def test_false_alarm_generators_never_reach_fire(self):
        clock = FakeClock()
        sim = SensorSimulator(config.SENSOR_MAP, clock=clock)
        det = _detector()
        sim.trigger_cooking_smoke("S4")
        sim.trigger_flame_glitch("S7")
        for k in range(120):
            clock.t = float(k)
            _tick(det, sim.read_sensor_data(), k)
        self.assertEqual(det.fire_room_ids(), [])


class SpreadAndRoutingTests(unittest.TestCase):
    def setUp(self):
        self.b = _building()

    def test_spread_times(self):
        arrival = predict_fire_arrival(self.b, ["ROOM_103"])
        self.assertEqual(arrival["ROOM_103"], 0)
        self.assertEqual(arrival["CORRIDOR_1"], config.SPREAD_SECONDS["corridor"])
        self.assertEqual(arrival["ROOM_101"], config.SPREAD_SECONDS["corridor"] + config.SPREAD_SECONDS["room"])
        self.assertNotIn("EXIT_1", arrival)                       # exits never burn
        self.assertIn("CORRIDOR_1", at_risk_places(arrival, 60))
        self.assertNotIn("ROOM_101", at_risk_places(arrival, 60))

    def test_multi_source_spread_takes_the_earliest(self):
        both = predict_fire_arrival(self.b, ["ROOM_103", "ROOM_105"])
        self.assertLessEqual(both["ROOM_107"], predict_fire_arrival(self.b, ["ROOM_103"])["ROOM_107"])

    def test_time_aware_route_is_fastest_and_stays_ahead(self):
        arrival = predict_fire_arrival(self.b, ["ROOM_103"])
        r = find_safe_route(self.b, "ROOM_103", {"ROOM_103"}, arrival)
        self.assertEqual(format_route(self.b, r.path), "Room 103 → Corridor 1 → EXIT 1")
        self.assertAlmostEqual(r.distance_m / config.WALK_SPEED_MPS, r.time_s, delta=0.2)
        self.assertGreater(r.time_s, 0)

    def test_route_is_rejected_when_the_fire_would_arrive_first(self):
        # fire reaches Corridor 1 almost at once -> nobody can pass it safely
        arrival = {"CORRIDOR_1": 3.0}
        r = find_safe_route(self.b, "ROOM_103", set(), arrival)
        self.assertNotIn("CORRIDOR_1", r.path)

    def test_plan_falls_back_to_risky_route(self):
        plan = plan_evacuation(self.b, ["ROOM_103"], spread={"CORRIDOR_1": 1.0, "CORRIDOR_2": 1.0}, horizon_s=60)
        route = plan.routes[0]
        self.assertTrue(route.found)
        self.assertTrue(route.risky)

    def test_plan_without_spread_is_plain_bfs(self):
        plan = plan_evacuation(self.b, ["ROOM_103"])
        self.assertEqual(plan.routes[0].algorithm, "BFS")
        self.assertFalse(plan.routes[0].risky)

    def test_time_aware_never_slower_than_bfs_in_hops_when_no_threat(self):
        """With no forecast constraint Dijkstra's route must be at least as fast as BFS's route."""
        for start in (n.id for n in self.b.rooms):
            bfs = find_evacuation_route(self.b, start, set())
            dij = find_safe_route(self.b, start, set(), {})
            bfs_time = sum(self.b.distance_m(a, c) for a, c in zip(bfs.path, bfs.path[1:])) / config.WALK_SPEED_MPS
            self.assertLessEqual(dij.time_s, bfs_time + 0.1, start)

    def test_blocked_everything_gives_no_route(self):
        plan = plan_evacuation(self.b, ["ROOM_105"], ["EXIT_1", "ROOM_107"], spread=predict_fire_arrival(self.b, ["ROOM_105"]))
        self.assertFalse(plan.routes[0].found)

    def test_alert_message_contains_eta_and_spread(self):
        det = _detector(self.b)
        _tick(det, {"S3": SensorReading(1, 700, 80.0)}, 0)
        arrival = predict_fire_arrival(self.b, det.fire_room_ids())
        plan = plan_evacuation(self.b, det.fire_room_ids(), spread=arrival, horizon_s=60)
        msg = generate_evacuation_message(generate_fire_alert(self.b, plan, det.active_fires()))
        self.assertIn("Estimated time to exit", msg)
        self.assertIn("Fire may spread to", msg)
        self.assertIn("Recommended Exit: EXIT 1", msg)


class ProtocolTests(unittest.TestCase):
    def test_rich_and_legacy_lines(self):
        got = parse_readings("S1:0\nS3:F=1,G=640,T=71.5\nS4:G=300\ngarbage\nS5:F=x")
        self.assertEqual(got["S1"], 0)
        self.assertEqual(got["S3"], SensorReading(1, 640.0, 71.5))
        self.assertEqual(got["S4"], SensorReading(None, 300.0, None))
        self.assertNotIn("S5", got)

    def test_reader_tracks_last_seen_and_rich_values(self):
        reader = ArduinoSerialReader("loop://")
        reader.connect()
        try:
            reader._serial.write(b"S2:F=0,G=130,T=24.5\n")
            data = reader.read_sensor_data()
            self.assertEqual(data["S2"].temp, 24.5)
            self.assertIn("S2", reader.last_seen)
        finally:
            reader.close()


class NotifierTests(unittest.TestCase):
    def _alert(self):
        b = _building()
        det = _detector(b)
        _tick(det, {"S3": SensorReading(1, 700, 80.0)}, 0)
        plan = plan_evacuation(b, det.fire_room_ids())
        alert = generate_fire_alert(b, plan, det.active_fires())
        return alert, generate_evacuation_message(alert)

    def test_unconfigured_channels_are_skipped_not_errors(self):
        alert, msg = self._alert()
        results = dispatch_alert(alert, msg, channels_from_env({}))
        self.assertTrue(all(r.status in ("sent", "skipped") for r in results))
        self.assertEqual([r.status for r in results if r.channel == "telegram"], ["skipped"])

    def test_channels_read_environment(self):
        env = {"FIRE_TELEGRAM_TOKEN": "t", "FIRE_TELEGRAM_CHAT_ID": "1", "FIRE_WEBHOOK_URL": "http://x"}
        configured = {c.name for c in channels_from_env(env) if c.configured}
        self.assertEqual(configured, {"dashboard", "telegram", "webhook"})

    def test_telegram_success_and_failure_are_isolated(self):
        alert, msg = self._alert()
        with mock.patch("urllib.request.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.status = 200
            self.assertTrue(TelegramChannel("t", "1").send(alert, msg).ok)
            self.assertIn(b"FIRE", urlopen.call_args[0][0].data)
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")):
            failed = TelegramChannel("t", "1").send(alert, msg)
            self.assertEqual(failed.status, "failed")
            ok_channel = DashboardChannel().send(alert, msg)            # others still work
            self.assertTrue(ok_channel.ok)

    def test_webhook_payload(self):
        alert, msg = self._alert()
        with mock.patch("urllib.request.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.status = 200
            WebhookChannel("http://example/hook").send(alert, msg)
            body = urlopen.call_args[0][0].data
        self.assertIn(b"Room 103", body)

    def test_email_uses_smtp(self):
        alert, msg = self._alert()
        with mock.patch("smtplib.SMTP") as smtp:
            r = EmailChannel("smtp.x", 587, "u", "p", "a@x", ["b@x"]).send(alert, msg)
        self.assertTrue(r.ok)
        smtp.return_value.__enter__.return_value.send_message.assert_called_once()

    def test_manager_new_fire_reminder_cooldown_and_all_clear(self):
        class Spy(DashboardChannel):
            name = "spy"
            sent = []

            def _deliver(self, alert, message):
                Spy.sent.append(message)
                return "ok"

        spy, mgr = Spy(), AlertManager(cooldown_s=10, repeat_s=100)
        alert, msg = self._alert()
        quiet = generate_fire_alert(_building(), plan_evacuation(_building(), []), [])
        t = T0
        self.assertEqual(mgr.process(alert, msg, [spy], t, background=False), "new fire")
        self.assertIsNone(mgr.process(alert, msg, [spy], t + timedelta(seconds=5), background=False))
        self.assertEqual(mgr.process(alert, msg, [spy], t + timedelta(seconds=101), background=False), "reminder")
        self.assertEqual(mgr.process(quiet, "", [spy], t + timedelta(seconds=120), background=False), "all clear")
        self.assertEqual(len(Spy.sent), 3)
        self.assertIn("ALL CLEAR", Spy.sent[-1])


class StorageTests(unittest.TestCase):
    def test_events_readings_and_purge(self):
        store = EventStore(":memory:", max_rows=10)
        store.add_event(T0, "S3", "Room 103", "FIRE")
        store.add_event(T0 + timedelta(seconds=1), "S3", "Room 103", "CLEARED")
        df = store.events()
        self.assertEqual(list(df["Event"]), ["CLEARED", "FIRE"])       # newest first
        det = _detector()
        for k in range(5):
            _tick(det, {"S1": CALM}, k)
            store.add_readings(T0 + timedelta(seconds=k), det.sensors, {})
        self.assertLessEqual(store.counts()["readings"], 10)            # purge keeps it bounded
        self.assertFalse(store.readings("S1").empty)
        store.clear_events()
        self.assertEqual(store.counts()["events"], 0)


if __name__ == "__main__":
    unittest.main()
