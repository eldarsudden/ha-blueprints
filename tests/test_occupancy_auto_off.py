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
        branch = config["actions"][0]
        cls.daylight_check = branch["choose"][0]["conditions"][-1]["value_template"]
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

    def vacancy(self, dim_lights, off_target):
        values = {
            "vacancy_dim_lights": dim_lights,
            "vacancy_brightness_pct": 20,
            "light_target": off_target,
        }
        for name, template in self.vacancy_variables.items():
            values[name] = self.render(template, **values)
        return values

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
        ], {})
        self.assertEqual(values["lights_to_dim"], ["light.bright"])
        self.assertEqual(values["switch_off_target"], {})

    def test_area_shutoff_excludes_dim_targets_and_overlapping_light_groups(self):
        original = {
            "area_id": "hall",
            "exclude": {"entity_id": "light.manual", "label_id": "keep_on"},
        }
        target = self.vacancy(["light.bright", "light.off"], original)["switch_off_target"]
        self.assertEqual(target["area_id"], "hall")
        self.assertEqual(target["exclude"]["label_id"], "keep_on")
        self.assertEqual(
            target["exclude"]["entity_id"],
            ["light.manual", "light.bright", "light.off", "light.group"],
        )

    def test_existing_shutoff_target_with_dimming_unconfigured(self):
        original = {"area_id": "hall", "exclude": {"label_id": "keep_on"}}
        values = self.vacancy([], original)
        self.assertEqual(values["switch_off_target"], original)
        self.assertEqual(values["lights_to_dim"], [])
