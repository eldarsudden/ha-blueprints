"""Verify light target exclusions and optional turn-on brightness."""

from ast import literal_eval
from math import isfinite
import unittest

from jinja2 import Environment, StrictUndefined
from jinja2.nativetypes import NativeEnvironment

from test_manual_override_and_modes import load


class LightTargetExclusions(unittest.TestCase):
    def control_entities(self, target):
        variables = {"selected_target": target, "selected_use_nightlight": True}
        env = Environment(undefined=StrictUndefined)
        env.globals.update(
            area_entities=lambda _: ["light.track", "light.ceiling", "light.ceiling_nightlight"],
            device_entities=lambda _: ["light.track"],
            states=lambda entity: "on" if entity.endswith("_nightlight") else "off",
        )
        for action in load("universal-light-control.yaml")["actions"][1:4]:
            for name, template in action["variables"].items():
                variables[name] = literal_eval(env.from_string(template).render(**variables).strip())
        return variables["control_entities"]

    def test_excluded_light_is_removed_after_expanding_selected_targets(self):
        target = {
            "area_id": "kitchen",
            "device_id": "track_device",
            "exclude": {"entity_id": ["light.track"]},
        }
        self.assertEqual(self.control_entities(target), ["light.ceiling_nightlight"])

    def test_excluded_nightlight_is_not_used_as_control_entity(self):
        target = {"area_id": "kitchen", "exclude": {"entity_id": "light.ceiling_nightlight"}}
        self.assertEqual(self.control_entities(target), ["light.track_nightlight", "light.ceiling"])

    def test_existing_targets_without_exclusions_still_use_active_nightlights(self):
        self.assertEqual(
            self.control_entities({"area_id": "kitchen"}),
            ["light.track_nightlight", "light.ceiling_nightlight"],
        )


class IlluminanceBrightness(unittest.TestCase):
    def test_action_data_uses_lux_only_for_turn_on_and_toggle(self):
        config = load("universal-light-control.yaml")
        inputs = config["blueprint"]["input"]["illuminance_section"]["input"]
        rows = inputs["brightness_lux_levels"]["default"]
        actions = config["actions"]
        templates = next(step["variables"] for step in actions
                         if "light_on_action_data" in step.get("variables", {}))
        branches = next(step["then"][0]["choose"] for step in actions if "if" in step)
        env = NativeEnvironment(undefined=StrictUndefined)

        def is_number(value):
            try:
                return isfinite(float(value))
            except (TypeError, ValueError):
                return False

        env.globals["is_number"] = is_number
        for operation, sensor, lux, table, expected in (
            ("on", "sensor.lux", "0", rows, 1),
            ("on", "sensor.lux", "49.9", rows, 50),
            ("on", "sensor.lux", "50", rows, 100),
            ("on", "sensor.lux", "unavailable", rows, 70),
            ("on", "sensor.lux", "-1", rows, 70),
            ("on", "sensor.lux", "0", rows[1:], 70),
            ("on", "", "0", rows, 70),
            ("individual", "sensor.lux", "2", rows, 1),
            ("individual", "", "2", rows, None),
            ("off", "sensor.lux", "2", rows, None),
        ):
            with self.subTest(operation=operation, sensor=sensor, lux=lux, expected=expected):
                env.globals["states"] = lambda _: lux
                values = dict(effective_operation=operation, illuminance_sensor=sensor,
                              brightness_lux_levels=table, selected_brightness=70,
                              selected_transition=1.5)
                for name, template in templates.items():
                    values[name] = env.from_string(template).render(**values)
                branch = next(branch for branch in branches if env.from_string(
                    branch["conditions"][0]["value_template"]
                ).render(**values))
                data = env.from_string(branch["sequence"][0]["data"]).render(**values)
                expected_data = {"transition": 1.5}
                if expected is not None:
                    expected_data["brightness_pct"] = expected
                self.assertEqual(data, expected_data)
