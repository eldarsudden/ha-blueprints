import ast
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest

from jinja2 import StrictUndefined
from jinja2.nativetypes import NativeEnvironment

from test_manual_override_and_modes import load


class OpeningLimitCurve(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bp = load("air-quality-window-ventilation.yaml")
        cls.loop = cls.bp["actions"][1]["repeat"]["sequence"][0]["variables"]
        cls.keys = ["nominal_outdoor_band", "candidate_outdoor_band", "warming_since", "outdoor_band", "warming_target", "effective_opening_limit"]

    def new_cycle(self, base=15):
        return dict(sensor_opening_percentage=base, outdoor_band=None, warming_since=None, warming_target=None,
                    outdoor_warm=15, outdoor_cool=10, outdoor_cold=0, outdoor_hysteresis=1,
                    outdoor_warmup_seconds=120, outdoor_thresholds_valid=True)

    def step(self, variables, temperature, seconds=0, enabled=True, valid=True):
        env = NativeEnvironment(undefined=StrictUndefined)
        env.globals["now"] = lambda: datetime.fromtimestamp(seconds, timezone.utc)
        env.globals["as_timestamp"] = lambda dt: dt.timestamp()
        variables["readings"] = SimpleNamespace(outdoor_enabled=enabled, outdoor_valid=valid, outdoor_temperature=temperature)
        for key in self.keys:
            variables[key] = env.from_string(self.loop[key]).render(**variables)
        return variables["effective_opening_limit"]

    def test_default_base_is_fifteen_in_blueprint(self):
        self.assertEqual(self.bp["blueprint"]["input"]["opening_section"]["input"]["sensor_opening_percentage"]["default"], 15)

    def test_temperature_boundaries_at_base_fifteen(self):
        for temperature, expected in [(20, 15), (15, 15), (14.9, 11), (10, 11), (9.9, 8), (0, 8), (-0.1, 4), (-30, 4)]:
            with self.subTest(temperature=temperature):
                self.assertEqual(self.step(self.new_cycle(), temperature), expected)

    def test_user_base_controls_every_threshold(self):
        for temperature, expected in [(20, 20), (12, 15), (5, 10), (-5, 5)]:
            with self.subTest(temperature=temperature):
                self.assertEqual(self.step(self.new_cycle(20), temperature), expected)

    def test_curve_does_not_depend_on_current_device_limit(self):
        for device_value in (1, 11, 70, 100):
            variables = self.new_cycle(20)
            variables["device_opening_limit"] = device_value
            self.assertEqual(self.step(variables, 5), 10)

    def test_small_base_stays_above_zero(self):
        self.assertEqual(self.step(self.new_cycle(1), -10), 1)

    def test_disabled_outdoor_sensor_preserves_existing_base(self):
        self.assertEqual(self.step(self.new_cycle(11), None, enabled=False), 11)

    def test_unavailable_outdoor_sensor_uses_conservative_quarter(self):
        self.assertEqual(self.step(self.new_cycle(20), None, valid=False), 5)

    def test_cooling_reduces_opening_immediately(self):
        variables = self.new_cycle()
        self.assertEqual(self.step(variables, 20), 15)
        self.assertEqual(self.step(variables, -1, 1), 4)

    def test_hysteresis_does_not_increase_opening_near_boundary(self):
        variables = self.new_cycle()
        self.assertEqual(self.step(variables, 14), 11)
        self.assertEqual(self.step(variables, 15.5, 300), 11)

    def test_increase_waits_for_continuous_warming(self):
        variables = self.new_cycle()
        self.step(variables, 14)
        self.assertEqual(self.step(variables, 16.1, 1), 11)
        self.assertEqual(self.step(variables, 16.2, 120), 11)
        self.assertEqual(self.step(variables, 16.3, 121), 15)

    def test_temperature_drop_cancels_warmup(self):
        variables = self.new_cycle()
        self.step(variables, 14)
        self.step(variables, 16.2, 1)
        self.step(variables, 14.5, 60)
        self.assertEqual(self.step(variables, 16.2, 121), 11)
        self.assertEqual(self.step(variables, 16.2, 241), 15)

    def test_outdoor_sensor_is_removed_from_automatic_room_lookup(self):
        env = NativeEnvironment(undefined=StrictUndefined)
        result = env.from_string(self.bp["variables"]["temperature_entities"]).render(
            selected_temperature_sensors=["sensor.room", "sensor.oair"],
            outdoor_temperature_entities=["sensor.oair"])
        self.assertEqual(result, ["sensor.room"])

    def test_only_automatically_opened_windows_are_adjusted(self):
        condition = self.bp["actions"][1]["repeat"]["sequence"][1]["if"][0]["value_template"]
        env = NativeEnvironment(undefined=StrictUndefined)
        variables = dict(readings=SimpleNamespace(outdoor_enabled=True), sensor_opening_entity="number.limit",
                         outdoor_thresholds_valid=True, automatic_windows=[], close_windows=[],
                         effective_opening_limit=4, last_applied_opening_limit=15, opening_position=0)
        self.assertFalse(env.from_string(condition).render(**variables))
        variables["automatic_windows"] = ["cover.automatic"]
        self.assertTrue(env.from_string(condition).render(**variables))
        variables["close_windows"] = ["cover.automatic"]
        self.assertFalse(env.from_string(condition).render(**variables))

    def readings(self, outdoor_state, outdoor_unit, apply_limit=True, *, co2="1500", co2_unit="ppm"):
        states = {"sensor.room": "23", "sensor.co2": co2, "sensor.outdoor": outdoor_state}
        units = {"sensor.room": "°C", "sensor.co2": co2_unit, "sensor.outdoor": outdoor_unit}
        env = NativeEnvironment(undefined=StrictUndefined)
        env.globals.update(states=lambda entity: states[entity], state_attr=lambda entity, attr: units[entity],
                           is_number=lambda value: value not in ["unknown", "unavailable"])
        result = env.from_string(self.bp["variables"]["readings"]).render(
            co2_entities=["sensor.co2"], tvoc_entities=[], temperature_entities=["sensor.room"],
            outdoor_temperature_entities=["sensor.outdoor"], apply_outdoor_opening_limit=apply_limit, selected_area="room", co2_open=1000, co2_close=800,
            tvoc_open=500, tvoc_close=250)
        return ast.literal_eval(result.strip()) if isinstance(result, str) else result

    def test_warm_weather_independent_of_opening_limit(self):
        env = NativeEnvironment(undefined=StrictUndefined)
        active = env.from_string(self.bp["variables"]["warm_weather_active"])
        for outside, enabled, expected in [("21", True, True), ("20.9", True, False),
                                           ("23", False, False), ("unavailable", True, False)]:
            with self.subTest(outside=outside, enabled=enabled):
                readings = self.readings(outside, "°C", apply_limit=False)
                self.assertFalse(readings["outdoor_enabled"])
                self.assertEqual(active.render(readings=readings, keep_open_in_warm_weather=enabled,
                                               warm_outdoor_threshold=21), expected)

    def test_warm_opening_still_requires_room_heat_and_configured_limit(self):
        env = NativeEnvironment(undefined=StrictUndefined)
        env.tests["is_state"] = lambda entity, state: state == "closed"
        sequence = self.bp["actions"][1]["repeat"]["sequence"]
        choose = next(action["choose"] for action in sequence if "choose" in action)
        conditions = [self.bp["conditions"][1], choose[1]["conditions"][0]]
        for condition in conditions:
            template = env.from_string(condition["value_template"])
            for room, curve, number, expected in [(23, False, "", True), (18, False, "", False),
                                                   (23, True, "", False), (23, True, "number.limit", True)]:
                with self.subTest(condition=condition["alias"], room=room, curve=curve, number=number):
                    readings = dict(air_valid=False, high=False, temperature_valid=True, temperature=room,
                                    outdoor_enabled=curve)
                    candidates = env.from_string(self.loop["opening_windows"]).render(
                        readings=readings, ventilation_demand=True, periodic_due=False,
                        co2_override_demand=False, reopening_temperature=21, windows=["cover.test"],
                        resting_windows=["cover.test"], opening_position=0,
                        sensor_opening_entity=number, outdoor_thresholds_valid=True)
                    self.assertEqual(template.render(opening_windows=candidates, open_windows=[]), expected)

    def test_warm_weather_suppresses_air_closure_but_keeps_cold_protection(self):
        env = NativeEnvironment(undefined=StrictUndefined)
        template = env.from_string(self.loop["close_windows"])
        for warm, expected in [(True, ["cover.cold"]), (False, ["cover.cold", "cover.auto"])]:
            self.assertEqual(template.render(readings=dict(air_valid=True, recovered=True),
                                             automatic_windows=["cover.auto"], cold_close_windows=["cover.cold"],
                                             periodic_deadlines={}, periodic_close_windows=[],
                                             warm_weather_active=warm), expected)

    def test_unconfigured_optional_number_still_compiles(self):
        target = self.bp["actions"][1]["repeat"]["sequence"][1]["then"][0]["target"]["entity_id"]
        self.assertEqual(target, "{{ sensor_opening_entity }}")

    def test_cold_override_requires_a_valid_high_co2_reading(self):
        for state, unit, expected in (("1000", "ppm", True), ("999", "ppm", False),
                                      ("1500", "ppb", False), ("unavailable", "ppm", False)):
            with self.subTest(state=state, unit=unit):
                self.assertEqual(self.readings("5", "°C", co2=state, co2_unit=unit)["co2_high"], expected)

    def test_outdoor_fahrenheit_is_converted_separately(self):
        result = self.readings("32", "°F")
        self.assertTrue(result["valid"])
        self.assertEqual(result["temperature"], 23)
        self.assertEqual(result["outdoor_temperature"], 0)

    def test_outdoor_kelvin_is_converted(self):
        self.assertEqual(self.readings("273.15", "K")["outdoor_temperature"], 0)

    def test_outdoor_failure_does_not_invalidate_room_cold_protection(self):
        result = self.readings("unavailable", "°C")
        self.assertTrue(result["temperature_valid"])
        self.assertTrue(result["valid"])
        self.assertFalse(result["outdoor_valid"])

    def test_missing_opening_actuator_blocks_new_opening_but_not_manual_window_protection(self):
        env = NativeEnvironment(undefined=StrictUndefined)
        windows = ["cover.window"]
        variables = dict(windows=windows, readings=dict(temperature_valid=True, temperature=23, outdoor_enabled=True),
                         reopening_temperature=22, sensor_opening_entity="", outdoor_thresholds_valid=True,
                         ventilation_demand=True, periodic_due=False, co2_override_demand=False,
                         resting_windows=windows, opening_position=0)
        template = self.bp["conditions"][1]["value_template"]
        env.tests["is_state"] = lambda entity, state: state == "closed"
        candidates = env.from_string(self.loop["opening_windows"]).render(**variables)
        self.assertFalse(env.from_string(template).render(open_windows=[], opening_windows=candidates))
        self.assertTrue(env.from_string(template).render(open_windows=windows, opening_windows=[]))


class PeriodicVentilation(unittest.TestCase):
    class CoverStates(dict):
        def __call__(self, entity):
            return self[entity].state

    @classmethod
    def setUpClass(cls):
        cls.bp = load("air-quality-window-ventilation.yaml")
        cls.sequence = cls.bp["actions"][1]["repeat"]["sequence"]
        cls.loop = cls.sequence[0]["variables"]

    def setUp(self):
        self.env = NativeEnvironment(undefined=StrictUndefined)
        self.now = 7200
        self.windows = self.CoverStates({
            "cover.first": SimpleNamespace(state="closed", last_changed=0),
            "cover.second": SimpleNamespace(state="closed", last_changed=60),
        })
        self.env.globals.update(
            now=lambda: self.now,
            as_timestamp=lambda value: value,
            states=self.windows,
        )
        self.env.tests["is_state"] = lambda entity, state: self.windows[entity].state == state
        self.env.globals["is_state"] = self.env.tests["is_state"]

    def render(self, template, **values):
        closed = [entity for entity, state in self.windows.items() if state.state == "closed"]
        values.setdefault("resting_windows", closed)
        values.setdefault("opening_position", 0)
        values.setdefault("open_windows", [])
        result = self.env.from_string(template).render(**values)
        return ast.literal_eval(result.strip()) if isinstance(result, str) else result

    def test_only_clock_ticks_start_a_scheduled_cycle(self):
        template = self.bp["variables"]["periodic_due"]
        values = dict(periodic_ventilation_enabled=True, periodic_interval_minutes=120)
        self.env.globals.update(as_local=lambda value: value, as_datetime=datetime.fromisoformat)
        tick_id = next(trigger["id"] for trigger in self.bp["triggers"]
                       if trigger["trigger"] == "time_pattern")
        slot = datetime(2026, 12, 9, 14)
        self.assertFalse(self.render(template, **values))
        self.assertFalse(self.render(template, trigger=dict(platform=None), **values))
        self.assertFalse(self.render(template, trigger=dict(id="startup", now=slot), **values))
        self.assertFalse(self.render(template, trigger=dict(id=tick_id, now=slot.replace(minute=1)), **values))
        self.assertTrue(self.render(template, trigger=dict(id=tick_id, now=slot), **values))
        self.assertFalse(self.render(template, trigger=dict(id=tick_id, now=slot.replace(fold=1)), **values))
        values["periodic_ventilation_enabled"] = False
        self.assertFalse(self.render(template, trigger=dict(id=tick_id, now=slot), **values))

    def test_interval_continues_across_midnight(self):
        template = self.bp["variables"]["periodic_due"]
        self.env.globals.update(as_local=lambda value: value, as_datetime=datetime.fromisoformat)
        for date, expected in (("1970-01-01T23:20", True), ("1970-01-02T00:00", False),
                               ("1970-01-02T00:10", True)):
            self.assertEqual(self.render(
                template, trigger=dict(id="minute_tick", now=datetime.fromisoformat(date)),
                periodic_ventilation_enabled=True, periodic_interval_minutes=50,
            ), expected)

    def test_scheduled_run_only_opens_once_and_requires_all_windows_closed(self):
        self.assertTrue(self.render(self.loop["periodic_due"], periodic_due=True, repeat=dict(first=True)))
        self.assertFalse(self.render(self.loop["periodic_due"], periodic_due=True, repeat=dict(first=False)))
        self.windows["cover.first"].state = "open"
        self.assertEqual(self.render(
            self.loop["opening_windows"], windows=list(self.windows), periodic_due=True,
            ventilation_demand=False, co2_override_demand=False, reopening_temperature=22,
            readings=dict(temperature_valid=True, temperature=23, outdoor_enabled=False),
        ), [])

    def test_periodic_mode_can_run_without_air_quality_sensors(self):
        condition = self.bp["conditions"][0]["value_template"]
        values = dict(windows=list(self.windows), co2_entities=[], tvoc_entities=[],
                      reopening_temperature=22, minimum_temperature=20)
        self.assertTrue(self.render(condition, periodic_ventilation_enabled=True, **values))
        self.assertFalse(self.render(condition, periodic_ventilation_enabled=False, **values))

    def test_periodic_opening_still_requires_room_heat_and_opening_limit(self):
        opening = next(action["choose"][1] for action in self.sequence if "choose" in action)
        for condition in (self.bp["conditions"][1], opening["conditions"][0]):
            for room, outdoor_limit, actuator, expected in (
                (22, False, "", True), (21, False, "", False), (22, True, "", False),
            ):
                with self.subTest(condition=condition["alias"], room=room, limit=outdoor_limit):
                    candidates = self.render(
                        self.loop["opening_windows"], windows=list(self.windows), periodic_due=True,
                        ventilation_demand=False, co2_override_demand=False, reopening_temperature=22,
                        readings=dict(temperature_valid=True, temperature=room, outdoor_enabled=outdoor_limit),
                        outdoor_thresholds_valid=True, sensor_opening_entity=actuator,
                    )
                    self.assertEqual(self.render(condition["value_template"], windows=list(self.windows),
                                                 opening_windows=candidates), expected)

    def test_high_co2_can_start_and_repeat_a_cold_cycle_after_the_pause(self):
        values = dict(windows=list(self.windows), reopening_temperature=22, minimum_temperature=20,
                      cold_ventilation_pause=60, outdoor_thresholds_valid=True, sensor_opening_entity="",
                      readings=dict(temperature_valid=True, temperature=19, outdoor_enabled=False,
                                    air_valid=False, high=True, co2_high=True),
                      periodic_due=False, warm_weather_active=False, allow_cold_co2_ventilation=True)
        for key in ("co2_override_demand", "ventilation_demand"):
            values[key] = self.render(self.loop[key], **values)
        self.assertTrue(values["co2_override_demand"])
        self.assertTrue(values["ventilation_demand"])
        self.assertEqual(self.render(self.loop["opening_windows"], **values), list(self.windows))
        first = next(iter(self.windows))

        self.windows[first].state = "open"
        values.update(open_windows=[first], cold_since={}, cold_close_delay=10)
        values["cold_since"] = self.render(self.loop["cold_since"], **values)
        self.now += 599
        self.assertEqual(self.render(self.loop["cold_close_windows"], **values), [])
        self.now += 1
        self.assertEqual(self.render(self.loop["cold_close_windows"], **values), [first])

        self.windows[first].state = "closed"
        self.windows[first].last_changed = self.now
        self.assertEqual(self.render(self.loop["opening_windows"], **values), ["cover.second"])
        self.now += 3600
        self.assertEqual(self.render(self.loop["opening_windows"], **values), list(self.windows))

    def test_cold_override_does_not_open_for_other_demand_or_without_temperature(self):
        for enabled, co2_high, temperature_valid, expected in (
            (False, True, True, []),
            (True, False, True, []),
            (True, True, False, []),
            (True, True, True, list(self.windows)),
        ):
            with self.subTest(enabled=enabled, co2_high=co2_high, temperature_valid=temperature_valid):
                readings = dict(temperature_valid=temperature_valid, temperature=19,
                                outdoor_enabled=False, co2_high=co2_high)
                override = self.render(self.loop["co2_override_demand"],
                                       allow_cold_co2_ventilation=enabled, readings=readings)
                self.assertEqual(self.render(
                    self.loop["opening_windows"], windows=list(self.windows), readings=readings,
                    co2_override_demand=override, ventilation_demand=True, periodic_due=True,
                    reopening_temperature=22, cold_ventilation_pause=30,
                ), expected)

    def closure(self, deadline, *, demand=False, air_valid=True, recovered=True, cold=False, state="open"):
        scheduled, manual = self.windows
        self.windows[scheduled].state = state
        self.windows[manual].state = "open"
        values = dict(periodic_deadlines={scheduled: deadline}, automatic_windows=[scheduled],
                      open_windows=[entity for entity in self.windows if self.windows[entity].state == "open"],
                      ventilation_demand=demand, warm_weather_active=False,
                      readings=dict(air_valid=air_valid, recovered=recovered),
                      cold_close_windows=[scheduled, manual] if cold else [])
        for key in ("periodic_deadlines", "automatic_windows", "periodic_close_windows", "close_windows"):
            values[key] = self.render(self.loop[key], **values)
        return values

    def test_only_cycle_windows_close_at_the_deadline(self):
        self.assertEqual(self.closure(7201)["close_windows"], [])
        self.assertEqual(self.closure(7200, recovered=False)["close_windows"], ["cover.first"])
        self.assertEqual(self.closure(7200, air_valid=False)["close_windows"], ["cover.first"])
        self.assertEqual(self.closure(7201, cold=True)["close_windows"], list(self.windows))

    def test_active_demand_takes_over_at_expiry(self):
        values = self.closure(7200, demand=True, recovered=False)
        self.assertEqual(values["periodic_deadlines"], {})
        self.assertEqual(values["automatic_windows"], ["cover.first"])
        self.assertEqual(values["close_windows"], [])

    def test_window_unavailability_preserves_the_deadline_until_it_can_close(self):
        values = self.closure(7200, state="unavailable")
        self.assertEqual(values["periodic_deadlines"], {"cover.first": 7200})
        self.assertEqual(values["close_windows"], [])
        self.assertEqual(self.closure(7200, state="closed")["periodic_deadlines"], {})

    def test_wait_wakes_at_the_next_deadline(self):
        wait = next(action for action in self.sequence if "wait_template" in action)
        self.assertEqual(self.render(wait["timeout"]["seconds"],
                                     periodic_deadlines={"cover.first": 7217},
                                     cold_since={}, cold_close_delay=0), 17)

    def test_partial_position_ends_a_cycle_and_can_start_the_next_one(self):
        first, second = self.windows
        self.windows[first].state = "open"
        self.env.filters["bitwise_and"] = lambda value, mask: value & mask
        statuses = {
            first: {"supported_features": 7, "current_position": 10},
            second: {"supported_features": 7, "current_position": 0},
        }
        self.env.globals["state_attr"] = lambda entity, attr: statuses[entity].get(attr)
        variables = dict(
            windows=list(self.windows), opening_position=35, closing_position=10,
            readings=dict(temperature_valid=True, temperature=23, outdoor_enabled=True),
            reopening_temperature=22, sensor_opening_entity="", outdoor_thresholds_valid=True,
            ventilation_demand=False, periodic_due=True, co2_override_demand=False,
            periodic_deadlines={first: self.now}, automatic_windows=[first],
        )
        for key in ("positionable_windows", "resting_windows", "open_windows",
                    "periodic_deadlines", "automatic_windows", "opening_windows"):
            template = self.loop[key] if key in self.loop else self.bp["variables"][key]
            variables[key] = self.render(template, **variables)
        self.assertEqual(variables["resting_windows"], [second, first])
        self.assertEqual(variables["open_windows"], [])
        self.assertEqual(variables["periodic_deadlines"], {})
        self.assertEqual(variables["automatic_windows"], [])
        self.assertEqual(variables["opening_windows"], [second, first])

        variables["periodic_due"] = False
        variables["ventilation_demand"] = True
        variables["positionable_windows"] = [first]
        self.assertEqual(self.render(self.loop["opening_windows"], **variables), [first])
        variables["opening_position"] = 10
        self.assertEqual(self.render(self.loop["opening_windows"], **variables), [])

    def test_percentage_commands_and_legacy_fallback(self):
        close, open_ = next(action["choose"] for action in self.sequence if "choose" in action)
        close_steps = close["sequence"][0]["repeat"]["sequence"]
        open_steps = open_["sequence"][1]["repeat"]["sequence"]
        close_service = next(step for step in close_steps if step.get("target"))
        open_service = next(step for step in open_steps if step.get("target"))
        partial = next(step["variables"]["partial_close"] for step in close_steps
                       if "partial_close" in step.get("variables", {}))
        window = next(iter(self.windows))
        for position, supported, expected in ((35, True, True), (35, False, False),
                                              (None, True, False), (5, True, False)):
            with self.subTest(position=position, supported=supported):
                self.env.globals["state_attr"] = lambda entity, attr: position
                enabled = self.render(
                    partial, repeat=dict(item=window), closing_position=10,
                    positionable_windows=[window] if supported else [],
                )
                self.assertEqual(enabled, expected)
                expected_action = "cover.set_cover_position" if expected else "cover.close_cover"
                expected_data = {"position": 10} if expected else {}
                values = dict(partial_close=enabled, closing_position=10)
                self.assertEqual(self.env.from_string(close_service["action"]).render(**values), expected_action)
                self.assertEqual(self.render(close_service["data"], **values), expected_data)

        for position, action, data in ((35, "cover.set_cover_position", {"position": 35}),
                                       (0, "cover.open_cover", {})):
            self.assertEqual(self.env.from_string(open_service["action"]).render(opening_position=position), action)
            self.assertEqual(self.render(open_service["data"], opening_position=position), data)


if __name__ == "__main__":
    unittest.main()
