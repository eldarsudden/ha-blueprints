"""Regression checks for the two-section occupancy lighting blueprint."""

from ast import literal_eval
from math import isfinite
from pathlib import Path
from types import SimpleNamespace
import unittest

from jinja2 import Environment, StrictUndefined
import yaml


class BlueprintLoader(yaml.SafeLoader):
    pass


BlueprintLoader.add_constructor("!input", lambda loader, node: loader.construct_scalar(node))
BLUEPRINT = Path(__file__).resolve().parents[1] / "occupancy-auto-off.yaml"


def light(name, state, **attributes):
    return SimpleNamespace(
        entity_id=f"light.{name}", domain="light", state=state, attributes=attributes
    )


def is_number(value):
    try:
        return isfinite(float(value))
    except (TypeError, ValueError):
        return False


class OccupancyLighting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = yaml.load(BLUEPRINT.read_text(), Loader=BlueprintLoader)
        cls.variables = cls.config["variables"]
        branch = cls.config["actions"][0]
        cls.arrival = branch["choose"][0]["sequence"]
        cls.arrival_variables = cls.arrival[0]["variables"]
        cls.vacancy = branch["default"][-1]["choose"][0]
        cls.vacancy_variables = cls.vacancy["sequence"][0]["variables"]
        cls.shutoff = branch["default"][-1]["choose"][1]["sequence"][0]["parallel"][0]

    def setUp(self):
        self.lights = {
            entity.entity_id: entity
            for entity in (
                light("bright", "on", brightness=200),
                light("at_limit", "on", brightness=51),
                light("dim", "on", brightness=20),
                light("off", "off", brightness=0),
                light("off_no_attribute", "off"),
                light("unknown_brightness", "on"),
                light("unavailable", "unavailable", brightness=200),
                light("group", "on", entity_id=["light.bright", "light.at_limit"]),
            )
        }
        self.lights["sensor.lux"] = SimpleNamespace(
            entity_id="sensor.lux", domain="sensor", state="12", attributes={}
        )
        self.areas = {
            "kitchen": ["light.group", "light.bright", "light.dim", "light.off",
                        "sensor.lux"],
            "living": ["light.at_limit", "light.off_no_attribute", "light.off"],
        }
        self.env = Environment(undefined=StrictUndefined)
        self.env.globals.update(expand=self.expand, is_number=is_number)
        self.env.filters.update(
            area_entities=lambda area: self.areas.get(area, []),
            device_entities=lambda _: ["light.off"],
            floor_entities=lambda _: self.areas["living"],
            label_entities=lambda _: [],
            label_areas=lambda _: ["kitchen"],
            label_devices=lambda _: [],
        )
        self.env.tests["is_hidden_entity"] = lambda _: False

    def expand(self, ids):
        if isinstance(ids, str):
            ids = [ids]
        entities = {}
        for entity_id in ids:
            entity = self.lights[entity_id]
            members = entity.attributes.get("entity_id")
            if members:
                entities.update({member.entity_id: member for member in self.expand(members)})
            else:
                entities[entity_id] = entity
        return list(entities.values())

    def render(self, template, **values):
        return literal_eval(self.env.from_string(template).render(**values).strip())

    def selected(self, lights=(), areas=(), excluded=()):
        return self.select_target({
            "entity_id": list(lights),
            "area_id": list(areas),
            "exclude": {"entity_id": list(excluded)},
        })

    def select_target(self, target):
        exclusions = self.render(self.variables["lighting_exclusions"], lighting_target=target)
        return self.render(self.variables["selected_light_ids"], lighting_target=target,
                           lighting_exclusions=exclusions)

    def test_area_selection_exclusions_and_deduplication(self):
        self.assertEqual(self.selected(areas=["kitchen"], excluded=["light.off"]),
                         ["light.bright", "light.dim"])
        self.assertNotIn("light.at_limit", self.selected(areas=["kitchen"]))
        self.assertCountEqual(
            self.selected(lights=["light.bright", "light.off_no_attribute"],
                          areas=["kitchen", "living"], excluded=["light.group"]),
            ["light.dim", "light.off", "light.off_no_attribute"],
        )
        self.assertEqual(self.selected(lights=["light.off"], excluded=["light.off"]), [])
        self.assertEqual(self.selected(areas=["missing"]), [])
        self.assertEqual(self.selected(), [])

    def test_target_supports_mixed_selections_and_structural_exclusions(self):
        self.assertCountEqual(
            self.select_target({
                "entity_id": "light.group",
                "label_id": ["kitchen_lights"],
                "floor_id": "downstairs",
                "exclude": {"area_id": "living", "device_id": ["plug"]},
            }),
            ["light.bright", "light.dim"],
        )

    def test_single_target_two_lighting_sections(self):
        inputs = self.config["blueprint"]["input"]
        self.assertEqual(list(inputs), ["occupancy_sensor", "illuminance_sensor", "lighting_target",
                                        "brightness_transition", "brightness_by_illuminance_enabled",
                                        "illuminance_brightness", "vacancy_dimming",
                                        "presence_lighting", "exhaust"])
        self.assertEqual(inputs["lighting_target"]["selector"],
                         {"target": {"entity": {"domain": "light"}}})
        vacant = inputs["vacancy_dimming"]["input"]
        occupied = inputs["presence_lighting"]["input"]
        self.assertNotIn("lighting_target", vacant)
        self.assertNotIn("illuminance_sensor", occupied)
        self.assertNotIn("lighting_target", occupied)
        self.assertEqual(vacant["vacancy_brightness_pct"]["default"], 20)
        self.assertEqual(vacant["vacancy_dimming_delay"]["default"], 1)
        self.assertFalse(vacant["light_off_enabled"]["default"])
        self.assertEqual(occupied["presence_brightness_pct"]["default"], 70)
        self.assertFalse(occupied["presence_light_enabled"]["default"])
        self.assertEqual(inputs["brightness_transition"]["default"], 2)
        self.assertFalse(inputs["brightness_by_illuminance_enabled"]["default"])
        self.assertTrue(inputs["illuminance_brightness"]["collapsed"])

    def test_default_illuminance_levels_span_darkness_and_daylight(self):
        section = self.config["blueprint"]["input"]["illuminance_brightness"]
        rows = section["input"]["brightness_lux_levels"]["default"]
        for lux, occupied, vacant in (
            (0, 1, 1), (4.9, 1, 1), (5, 15, 3), (25, 50, 10),
            (49.9, 50, 10), (50, 100, 20), (250, 100, 20), (None, 70, 20),
        ):
            for event, expected in (("presence_on", occupied), ("vacancy_dim", vacant)):
                with self.subTest(lux=lux, event=event):
                    self.assertEqual(self.render(
                        self.variables["selected_brightness"], trigger=SimpleNamespace(id=event),
                        illuminance_reading=lux, brightness_lux_levels=rows,
                        brightness_by_illuminance_enabled=True,
                        presence_base_pct=70, vacancy_base_pct=20,
                    ), expected)

    def test_shared_illuminance_table_and_inclusive_boundaries(self):
        rows = [
            dict(min_lux=50, occupied_brightness=50, vacant_brightness=10),
            dict(min_lux=0, occupied_brightness=80, vacant_brightness=25),
            dict(min_lux=20, occupied_brightness=65),
            dict(min_lux=30, vacant_brightness=15, occupied_brightness=None),
            dict(min_lux=100, occupied_brightness=0, vacant_brightness=0),
        ]
        for event, lux, expected in (
            ("presence_on", "0", 80), ("presence_on", "19.9", 80),
            ("presence_on", "30", 65), ("presence_on", "50", 50),
            ("vacancy_dim", "29", 25), ("vacancy_dim", "30", 15),
            ("vacancy_dim", "50", 10), ("presence_on", "100", 0),
            ("vacancy_dim", "100", 0), ("presence_on", "unavailable", 70),
            ("vacancy_dim", "-1", 20), ("vacancy_dim", None, 20),
        ):
            with self.subTest(event=event, lux=lux):
                self.assertEqual(self.render(
                    self.variables["selected_brightness"], trigger=SimpleNamespace(id=event),
                    illuminance_reading=lux, brightness_lux_levels=rows,
                    brightness_by_illuminance_enabled=True,
                    presence_base_pct=70, vacancy_base_pct=20,
                ), expected)

    def test_fixed_levels_and_smooth_transition(self):
        for event, brightness, transition, expected in (
            ("presence_on", 70, 2, {"brightness_pct": 70, "transition": 2}),
            ("vacancy_dim", 20, 2, {"brightness_pct": 20, "transition": 2}),
            ("presence_on", 0, 0, {}),
            ("vacancy_dim", 15, 0, {"brightness_pct": 15}),
        ):
            with self.subTest(event=event, brightness=brightness):
                actual = self.render(
                    self.variables["selected_brightness"], trigger=SimpleNamespace(id=event),
                    illuminance_reading=10, brightness_by_illuminance_enabled=False,
                    brightness_lux_levels=[
                        dict(min_lux=0, occupied_brightness=100, vacant_brightness=100),
                    ],
                    presence_base_pct=brightness, vacancy_base_pct=brightness,
                )
                self.assertEqual(actual, brightness)
                self.assertEqual(self.render(self.variables["brightness_data"],
                                 selected_brightness=actual,
                                 brightness_transition=transition), expected)

    def test_turn_on_requires_enabled_and_valid_lux_below_threshold(self):
        for sensor, lux, enabled, expected in (
            ("", None, True, True), ("", None, False, False),
            ("sensor.lux", "0", True, True), ("sensor.lux", "99.9", True, True),
            ("sensor.lux", "100", True, False), ("sensor.lux", "500", True, False),
            ("sensor.lux", "unknown", True, False), ("sensor.lux", "-1", True, False),
            ("sensor.lux", "nan", True, False), ("sensor.lux", "10", False, False),
        ):
            with self.subTest(sensor=sensor, lux=lux, enabled=enabled):
                self.assertEqual(self.render(self.arrival_variables["allow_turn_on"],
                                 presence_light_enabled=enabled, illuminance_sensor=sensor,
                                 illuminance_reading=lux, illuminance_threshold=100), expected)

    def test_arrival_adjusts_on_lights_and_optionally_switches_on_off_lights(self):
        lights = ["light.group", "light.dim", "light.off", "light.off_no_attribute",
                  "light.unknown_brightness", "light.unavailable"]
        members = self.selected(lights=lights)
        for enabled, brightness, expected in (
            (False, 70, ["light.bright", "light.at_limit", "light.dim"]),
            (True, 70, ["light.bright", "light.at_limit", "light.dim",
                        "light.off", "light.off_no_attribute"]),
            (False, 0, []),
            (True, 0, ["light.off", "light.off_no_attribute"]),
        ):
            with self.subTest(enabled=enabled, brightness=brightness):
                self.assertEqual(self.render(self.arrival_variables["lights_on_arrival"],
                                 selected_light_ids=members, selected_brightness=brightness,
                                 allow_turn_on=enabled), expected)
        self.assertEqual(self.arrival[-1]["data"], "{{ brightness_data }}")

    def test_vacancy_dimming_only_lowers_on_lights(self):
        lights = ["light.group", "light.dim", "light.off", "light.off_no_attribute",
                  "light.unknown_brightness", "light.unavailable"]
        self.assertEqual(self.render(self.vacancy_variables["lights_to_dim"],
                         selected_light_ids=self.selected(lights=lights), selected_brightness=20), ["light.bright"])
        gate = self.vacancy["conditions"][-1]["value_template"]
        self.assertFalse(self.render(gate, selected_brightness=0))
        self.assertTrue(self.render(gate, selected_brightness=20))
        self.assertEqual(self.vacancy["sequence"][-1]["data"], "{{ brightness_data }}")

    def test_exclusion_is_shared_across_arrival_dimming_and_shutoff(self):
        selected = self.selected(areas=["kitchen"], excluded=["light.bright", "light.off"])
        self.assertEqual(selected, ["light.dim"])
        self.assertEqual(self.render(self.arrival_variables["lights_on_arrival"],
                         selected_light_ids=selected, selected_brightness=70,
                         allow_turn_on=True), ["light.dim"])
        self.assertEqual(self.render(self.vacancy_variables["lights_to_dim"],
                         selected_light_ids=selected, selected_brightness=1), ["light.dim"])
        self.assertEqual(self.render(self.vacancy_variables["lights_to_dim"],
                         selected_light_ids=selected, selected_brightness=20), [])
        for action, variable in (
            (self.arrival[-1], "lights_on_arrival"),
            (self.vacancy["sequence"][-1], "lights_to_dim"),
            (self.shutoff["sequence"][-1], "selected_light_ids"),
        ):
            exclusions = {"entity_id": ["light.bright", "light.off"]}
            self.assertEqual(
                self.render(action["target"], lighting_exclusions=exclusions, **{variable: selected}),
                {"entity_id": ["light.dim"], "exclude": exclusions},
            )

    def test_shutoff_switch_uses_same_list_and_preserves_independent_delays(self):
        triggers = {item["id"]: item for item in self.config["triggers"]}
        self.assertEqual(triggers["vacancy_dim"]["for"], {"seconds": "vacancy_dimming_delay"})
        self.assertEqual(triggers["light_off"]["for"], "light_delay")
        self.assertEqual(triggers["exhaust_off"]["for"], "exhaust_delay")
        sequence = self.shutoff["sequence"]
        gate = sequence[0]["value_template"]
        self.assertFalse(self.render(gate, light_off_enabled=False, selected_light_ids=["light.off"]))
        self.assertFalse(self.render(gate, light_off_enabled=True, selected_light_ids=[]))
        self.assertTrue(self.render(gate, light_off_enabled=True, selected_light_ids=["light.off"]))
        self.assertEqual(sequence[-1]["action"], "light.turn_off")
        self.assertEqual(self.render(sequence[-1]["target"], lighting_exclusions={},
                                     selected_light_ids=["light.off"]), {"entity_id": ["light.off"]})


if __name__ == "__main__":
    unittest.main()
