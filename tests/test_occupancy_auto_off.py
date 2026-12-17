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
        cls.daylight_check = branch["choose"][0]["conditions"][-1]["value_template"]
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
                    illuminance_sensor="sensor.room_lux",
                    presence_lux_levels=[dict(min_lux=50, brightness=40),
                                         dict(min_lux=0, brightness=70)],
                    vacancy_lux_levels=[dict(min_lux=50, brightness=10)],
                ), expected)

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
