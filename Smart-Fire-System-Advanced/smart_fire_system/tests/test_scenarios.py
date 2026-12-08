"""Automated checks for every feature and demo scenario.

Run from the project folder with:

    python -m unittest discover tests -v

No Arduino and no browser needed.
"""
from __future__ import annotations

import unittest
from pathlib import Path

import networkx as nx

import config
from modules.alerts import generate_evacuation_message, generate_fire_alert
from modules.building import Building, BuildingConfigError, validate_sensor_map
from modules.fire_detection import FireDetector
from modules.route_planner import (  # noqa: E501
    STATUS_NO_ROUTE,
    STATUS_NORMAL,
    STATUS_ROUTE_FOUND,
    find_evacuation_route,
    format_route,
    plan_evacuation,
)
from modules.serial_reader import ArduinoSerialReader, SerialConnectionError, parse_sensor_text
from modules.simulator import SCENARIOS, SensorSimulator


def _building() -> Building:
    return Building.from_json(config.BUILDING_FILE)


def _run_scenario(building: Building, key: str):
    """Apply a demo scenario exactly like the dashboard does and return (plan, alert, message)."""
    scenario = next(s for s in SCENARIOS if s.key == key)
    sim = SensorSimulator(config.SENSOR_MAP)
    sim.apply_scenario(scenario)
    detector = FireDetector(config.SENSOR_MAP, {r.id: r.name for r in building.rooms})
    detector.update(sim.read_sensor_data())
    plan = plan_evacuation(building, detector.fire_room_ids(), scenario.blocked_nodes)
    alert = generate_fire_alert(building, plan, detector.active_fires(), detector.active_warnings())
    return plan, alert, generate_evacuation_message(alert)


class BuildingTests(unittest.TestCase):
    def test_sample_building_layout(self):
        b = _building()
        self.assertEqual(len(b.rooms), 8)
        self.assertEqual(len(b.corridors), 2)
        self.assertEqual(len(b.exits), 2)
        self.assertTrue(nx.is_connected(b.graph))

    def test_sensor_map_points_to_rooms(self):
        validate_sensor_map(_building(), config.SENSOR_MAP)   # must not raise
        with self.assertRaises(BuildingConfigError):
            validate_sensor_map(_building(), {"S1": "ROOM_999"})

    def test_bad_files_give_readable_errors(self):
        with self.assertRaises(BuildingConfigError):
            Building.from_json(Path("does_not_exist.json"))


class DetectorTests(unittest.TestCase):
    def test_events_only_on_change(self):
        b = _building()
        det = FireDetector(config.SENSOR_MAP, {r.id: r.name for r in b.rooms})
        self.assertEqual(det.update({"S3": 0}), [])                       # no change
        events = det.update({"S3": 1})
        self.assertEqual([(e.sensor_id, e.room_name, e.event) for e in events],
                         [("S3", "Room 103", "FIRE")])
        self.assertEqual(det.update({"S3": 1}), [])                       # still fire -> no new event
        self.assertEqual(det.update({"S3": 0})[0].event, "CLEARED")

    def test_unknown_sensor_is_ignored(self):
        b = _building()
        det = FireDetector(config.SENSOR_MAP, {r.id: r.name for r in b.rooms})
        self.assertEqual(det.update({"S99": 1}), [])
        self.assertIn("S99", det.unknown_sensors)


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        self.b = _building()

    def test_1_normal(self):
        plan, alert, message = _run_scenario(self.b, "normal")
        self.assertEqual(plan.status, STATUS_NORMAL)
        self.assertFalse(alert.active)
        self.assertIn("No fire detected", message)

    def test_2_single_fire(self):
        plan, alert, message = _run_scenario(self.b, "single")
        self.assertEqual(alert.location_names, ["Room 103"])
        self.assertEqual(plan.status, STATUS_ROUTE_FOUND)
        self.assertEqual(format_route(self.b, plan.routes[0].path), "Room 103 → Corridor 1 → EXIT 1")
        self.assertIn("Recommended Exit: EXIT 1", message)

    def test_3_different_fire_changes_exit(self):
        plan, _, _ = _run_scenario(self.b, "different")
        self.assertEqual(plan.routes[0].exit_id, "EXIT_2")

    def test_4_multiple_fires(self):
        plan, alert, message = _run_scenario(self.b, "multiple")
        self.assertEqual(alert.location_names, ["Room 102", "Room 105"])
        self.assertEqual(len(plan.routes), 2)
        self.assertIn("MULTIPLE FIRE ALERT", message)
        for route in plan.routes:                        # no route may cross the OTHER fire room
            others = set(plan.fire_room_ids) - {route.origin_id}
            self.assertFalse(others & set(route.path))

    def test_7_cooking_smoke_is_not_a_fire(self):
        plan, alert, message = _run_scenario(self.b, "cooking")
        self.assertFalse(alert.active)
        self.assertEqual(alert.warning_locations, ["Room 104"])
        self.assertIn("EARLY WARNING", message)

    def test_8_glare_is_not_a_fire(self):
        _, alert, _ = _run_scenario(self.b, "glare")
        self.assertFalse(alert.active)

    def test_5_blocked_exit_uses_other_exit(self):
        plan, _, _ = _run_scenario(self.b, "blocked_exit")
        self.assertEqual(plan.available_exits, ["EXIT_2"])
        self.assertEqual(plan.routes[0].exit_id, "EXIT_2")
        self.assertNotIn("EXIT_1", plan.routes[0].path)

    def test_6_no_route(self):
        plan, _, message = _run_scenario(self.b, "no_route")
        self.assertEqual(plan.status, STATUS_NO_ROUTE)
        self.assertIn("NO AVAILABLE ROUTE FOUND", message)


class RoutePlannerTests(unittest.TestCase):
    def test_bfs_matches_networkx_shortest_path_everywhere(self):
        """BFS must return a shortest path from every start node, with every possible single block."""
        b = _building()
        for start in (n.id for n in b.nodes if n.type != "exit"):
            for blocked_node in [None] + [n.id for n in b.nodes if n.id != start]:
                blocked = {blocked_node} if blocked_node else set()
                result = find_evacuation_route(b, start, blocked)
                sub = b.graph.subgraph([n for n in b.graph if n not in blocked])
                goals = [e.id for e in b.exits if e.id not in blocked]
                lengths = [nx.shortest_path_length(sub, start, g) for g in goals if nx.has_path(sub, start, g)]
                if lengths:
                    self.assertTrue(result.found, (start, blocked))
                    self.assertEqual(result.steps, min(lengths), (start, blocked))
                else:
                    self.assertFalse(result.found, (start, blocked))

    def test_route_never_enters_blocked_node(self):
        b = _building()
        result = find_evacuation_route(b, "ROOM_104", {"CORRIDOR_2"})
        self.assertNotIn("CORRIDOR_2", result.path)

    def test_custom_origin(self):
        b = _building()
        plan = plan_evacuation(b, ["ROOM_103"], origin_override="ROOM_108")
        self.assertEqual(format_route(b, plan.routes[0].path), "Room 108 → EXIT 2")


class SerialProtocolTests(unittest.TestCase):
    def test_parser(self):
        self.assertEqual(parse_sensor_text("S1:0\r\nS3:1\nnoise\nS4:7"), {"S1": 0, "S3": 1})
        self.assertEqual(parse_sensor_text("S2:1,S5:0"), {"S2": 1, "S5": 0})

    def test_simulator_speaks_the_arduino_protocol(self):
        sim = SensorSimulator(config.SENSOR_MAP)
        sim.trigger_developed_fire("S3")
        self.assertRegex(sim.serial_text(), r"S3:F=1,G=\d+,T=\d+\.\d\n")
        self.assertEqual(sim.read_sensor_data()["S3"].flame, 1)

    def test_reader_with_virtual_port(self):
        reader = ArduinoSerialReader("loop://")
        reader.connect()
        try:
            reader._serial.write(b"S1:0\nS3:1\nS4:")        # last line incomplete
            self.assertEqual(reader.read_sensor_data(), {"S1": 0, "S3": 1})
            reader._serial.write(b"1\n")
            self.assertEqual(reader.read_sensor_data()["S4"], 1)
        finally:
            reader.close()

    def test_bad_port_raises_readable_error(self):
        with self.assertRaises(SerialConnectionError):
            ArduinoSerialReader("COM99").connect()


if __name__ == "__main__":
    unittest.main()
