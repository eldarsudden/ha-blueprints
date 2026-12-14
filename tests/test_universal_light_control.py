"""Verify light target exclusions before selecting nightlight entities."""

from ast import literal_eval
import unittest

from jinja2 import Environment, StrictUndefined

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
