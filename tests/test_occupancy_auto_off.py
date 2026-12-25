"""Regression checks for vacancy dimming and daylight gating."""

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
        config = yaml.load(BLUEPRINT.read_text(), Loader=BlueprintLoader)
        cls.level_template = config["variables"]["selected_brightness"]
        branch = config["actions"][0]
        cls.arrival = branch["choose"][0]["sequence"]
        cls.restore_condition = cls.arrival[0]["if"][0]["value_template"]
        cls.restore_variables = cls.arrival[0]["then"][0]["variables"]
        cls.arrival_target = cls.arrival[1]["variables"]["arrival_target"]
        cls.turn_on_condition = cls.arrival[2]["if"][0]["value_template"]
        cls.daylight_check = cls.arrival[2]["if"][-1]["value_template"]
        cls.config = config
        cls.vacancy_variables = branch["default"][-1]["choose"][0]["sequence"][0]["variables"]

    def setUp(self):
        self.lights = {
            entity.entity_id: entity
            for entity in (
                light("bright", "on", brightness=200),
                light("at_limit", "on", brightness=51),
                light("dim", "on", brightness=20),
                light("off", "off", brightness=200),
                light("unknown_brightness", "on"),
                light("unavailable", "unavailable", brightness=200),
                light("group", "on", entity_id=["light.bright", "light.at_limit"]),
            )
        }
        self.env = Environment(undefined=StrictUndefined)
        self.env.globals.update(
            states=SimpleNamespace(light=list(self.lights.values())),
            expand=self.expand,
        )
        self.env.globals["is_number"] = is_number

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

    def vacancy(self, dim_lights):
        values = {
            "vacancy_dim_lights": dim_lights,
            "vacancy_brightness_pct": 20,
        }
        for name, template in self.vacancy_variables.items():
            values[name] = self.render(template, **values)
        return values

    def test_lux_levels_by_occupancy_and_inclusive_boundary(self):
        for event, lux, expected in (
            ("presence_on", "0", 70), ("presence_on", "49.9", 70),
            ("presence_on", "50", 40), ("light_off", "50", 10),
            ("light_off", "49", None), ("light_off", "unavailable", None),
            ("presence_on", "-1", None),
        ):
            with self.subTest(event=event, lux=lux):
                self.env.globals["states"] = lambda entity_id: lux
                self.assertEqual(self.render(
                    self.level_template, trigger=SimpleNamespace(id=event),
                    illuminance_sensor="sensor.room_lux", brightness_lux_levels=[],
                    presence_lux_levels=[dict(min_lux=50, brightness=40),
                                         dict(min_lux=0, brightness=70)],
                    vacancy_lux_levels=[dict(min_lux=50, brightness=10)],
                ), expected)

    def test_shared_table_uses_separate_columns_and_skips_blank_values(self):
        rows = [
            dict(min_lux=50, occupied_brightness=50, vacant_brightness=10),
            dict(min_lux=0, occupied_brightness=80, vacant_brightness=25),
            dict(min_lux=20, occupied_brightness=65),
            dict(min_lux=30, vacant_brightness=15, occupied_brightness=None),
        ]
        for event, lux, expected in (
            ("presence_on", "0", 80), ("presence_on", "30", 65),
            ("presence_on", "50", 50), ("vacancy_dim", "29", 25),
            ("vacancy_dim", "30", 15), ("vacancy_dim", "50", 10),
            ("presence_on", "unavailable", None), ("vacancy_dim", "-1", None),
        ):
            with self.subTest(event=event, lux=lux):
                self.env.globals["states"] = lambda entity_id: lux
                self.assertEqual(self.render(
                    self.level_template, trigger=SimpleNamespace(id=event),
                    illuminance_sensor="sensor.room_lux", brightness_lux_levels=rows,
                    presence_lux_levels=[dict(min_lux=0, brightness=99)],
                    vacancy_lux_levels=[dict(min_lux=0, brightness=99)],
                ), expected)

    def test_fixed_levels_and_transitions(self):
        templates = self.config["variables"]
        for selected, fixed, transition, expected_arrival, expected_vacancy in (
            (None, 0, 0, {}, {"brightness_pct": 20}),
            (None, 70, 2.5, {"brightness_pct": 70, "transition": 2.5},
             {"brightness_pct": 20, "transition": 2.5}),
            (40, 70, 2, {"brightness_pct": 40, "transition": 2},
             {"brightness_pct": 40, "transition": 2}),
        ):
            with self.subTest(selected=selected, fixed=fixed, transition=transition):
                occupied = self.render(templates["occupied_brightness_pct"],
                                       selected_brightness=selected, presence_base_pct=fixed)
                vacant = self.render(templates["vacancy_brightness_pct"],
                                     selected_brightness=selected, vacancy_base_pct=20)
                self.assertEqual(self.render(templates["presence_light_data"],
                                 occupied_brightness_pct=occupied,
                                 brightness_transition=transition), expected_arrival)
                self.assertEqual(self.render(templates["vacancy_light_data"],
                                 vacancy_brightness_pct=vacant,
                                 brightness_transition=transition), expected_vacancy)

    def test_restoring_already_on_lights_is_independent_of_turn_on(self):
        self.assertTrue(self.render(self.restore_condition, restore_dimmed_lights=True,
                                    occupied_brightness_pct=70))
        self.assertFalse(self.render(self.restore_condition, restore_dimmed_lights=False,
                                     occupied_brightness_pct=70))
        self.assertFalse(self.render(self.restore_condition, restore_dimmed_lights=True,
                                     occupied_brightness_pct=None))
        self.assertFalse(self.render(self.turn_on_condition, arrival_target={}))
        self.env.globals["states"] = lambda entity_id: "500"
        self.assertFalse(self.render(self.daylight_check, illuminance_sensor="sensor.room_lux",
                                     illuminance_threshold=100))
        self.assertEqual(self.render(self.restore_variables["lights_to_restore"],
                         vacancy_dim_lights=["light.group", "light.dim", "light.off",
                                             "light.unavailable", "light.unknown_brightness"]),
                         ["light.bright", "light.at_limit", "light.dim"])
        call = self.arrival[0]["then"][1]["then"][0]
        self.assertEqual(call["target"], {"entity_id": "{{ lights_to_restore }}"})
        self.assertEqual(call["data"], "{{ presence_light_data }}")

    def test_off_light_switch_reuses_dimming_lights_or_explicit_target(self):
        for enabled, restore, explicit, lights, expected in (
            (False, True, {}, ["light.off"], {}),
            (False, True, {"entity_id": ["light.off"]}, ["light.off"], {}),
            (True, True, {}, ["light.off", "light.group", "light.unavailable"],
             {"entity_id": ["light.off"]}),
            (True, True, {}, ["light.group", "light.unavailable"], {}),
            (True, False, {}, ["light.off"], {}),
            (True, True, {"area_id": ["kitchen"]}, ["light.off"], {"area_id": ["kitchen"]}),
            (True, False, {"entity_id": ["light.off"]}, [], {"entity_id": ["light.off"]}),
        ):
            with self.subTest(enabled=enabled, restore=restore, explicit=explicit, lights=lights):
                target = self.render(self.arrival_target, presence_light_enabled=enabled,
                                     restore_dimmed_lights=restore, presence_light_target=explicit,
                                     vacancy_dim_lights=lights)
                self.assertEqual(target, expected)
                self.assertEqual(self.render(self.turn_on_condition, arrival_target=target),
                                 bool(expected))
        turn_on = self.arrival[2]["then"][0]
        self.assertEqual(turn_on["target"], "{{ arrival_target }}")
        self.assertEqual(turn_on["data"], "{{ presence_light_data }}")

    def test_shared_table_defaults_and_legacy_inputs_preserved(self):
        sections = self.config["blueprint"]["input"]
        settings = sections["brightness_settings"]["input"]
        self.assertEqual(settings["brightness_lux_levels"]["default"], [])
        self.assertEqual(settings["presence_brightness_pct"]["default"], 0)
        self.assertEqual(settings["vacancy_brightness_pct"]["default"], 20)
        self.assertEqual(settings["brightness_transition"]["default"], 0)
        self.assertFalse(sections["presence_lighting"]["input"]["restore_dimmed_lights"]["default"])
        legacy = sections["legacy_brightness_settings"]
        self.assertTrue(legacy["collapsed"])
        self.assertEqual(set(legacy["input"]), {"presence_lux_levels", "vacancy_lux_levels"})
        for value in legacy["input"].values():
            self.assertEqual(value["default"], [])
            self.assertEqual(set(value["selector"]["object"]["fields"]), {"min_lux", "brightness"})

    def test_arrival_lighting_without_an_illuminance_sensor(self):
        self.assertTrue(self.render(
            self.daylight_check, illuminance_sensor="", illuminance_threshold=100
        ))

    def test_arrival_lighting_checks_valid_lux_below_threshold(self):
        for reading, expected in (
            ("0", True), ("99.5", True), ("100", False), ("101", False),
            ("unknown", False), ("unavailable", False), ("-1", False), ("nan", False),
        ):
            with self.subTest(reading=reading):
                self.env.globals["states"] = lambda entity_id: reading
                actual = self.render(
                    self.daylight_check,
                    illuminance_sensor="sensor.room_lux",
                    illuminance_threshold=100,
                )
                self.assertEqual(actual, expected)

    def test_dimming_only_lowers_lights_already_on(self):
        values = self.vacancy([
            "light.group", "light.dim", "light.off",
            "light.unknown_brightness", "light.unavailable",
        ])
        self.assertEqual(values["lights_to_dim"], ["light.bright"])

    def test_dimming_and_shutoff_have_separate_triggers(self):
        triggers = {item["id"]: item for item in self.config["triggers"]}
        self.assertNotIn("for", triggers["vacancy_dim"])
        self.assertEqual(triggers["light_off"]["for"], "light_delay")
        branches = self.config["actions"][0]["default"][-1]["choose"]
        shutoff = next(b for b in branches if b["conditions"][0]["id"] == "light_off")
        action = shutoff["sequence"][0]["parallel"][0]["sequence"][-1]
        self.assertEqual(action, {"action": "light.turn_off", "target": "light_target"})
