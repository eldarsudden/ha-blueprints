import ast
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest

from jinja2 import StrictUndefined
from jinja2.nativetypes import NativeEnvironment

from test_manual_override_and_modes import load


class VentilationReadings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bp = load("air-quality-window-ventilation.yaml")
        cls.loop = cls.bp["actions"][1]["repeat"]["sequence"][1]["variables"]

    def test_outdoor_sensor_is_removed_from_automatic_room_lookup(self):
        env = NativeEnvironment(undefined=StrictUndefined)
        result = env.from_string(self.bp["variables"]["temperature_entities"]).render(
            selected_temperature_sensors=["sensor.room", "sensor.outdoor"],
            outdoor_temperature_entities=["sensor.outdoor"])
        self.assertEqual(result, ["sensor.room"])

    def readings(self, outdoor_state, outdoor_unit, *, co2="1500", co2_unit="ppm", **source):
        states = {"sensor.room": "23", "sensor.co2": co2, "sensor.outdoor": outdoor_state}
        units = {"sensor.room": "°C", "sensor.co2": co2_unit, "sensor.outdoor": outdoor_unit}
        units["weather.home"] = "°F"
        env = NativeEnvironment(undefined=StrictUndefined)
        env.globals.update(now=lambda: 10000, as_timestamp=lambda stamp, default=None: stamp,
                           states=lambda entity: states[entity], state_attr=lambda entity, attr: units[entity],
                           is_number=lambda value: value not in ["unknown", "unavailable"])
        result = env.from_string(self.bp["variables"]["readings"]).render(
            co2_entities=["sensor.co2"], tvoc_entities=[], temperature_entities=["sensor.room"],
            outdoor_temperature_entities=["sensor.outdoor"], selected_area="room", co2_open=1000, co2_close=800,
            tvoc_open=500, tvoc_close=250, **source)
        return ast.literal_eval(result.strip()) if isinstance(result, str) else result

    def test_hourly_forecast_and_position_fallback(self):
        env = NativeEnvironment(undefined=StrictUndefined)
        opening = env.from_string(self.bp["variables"]["opening_position"])
        levels = [dict(minimum=10, position=25), dict(minimum=0, position=8)]
        for rows, celsius, position in [
            ([dict(datetime=11000, temperature=50), dict(datetime=14000, temperature=32)], 10, 25),
            ([dict(datetime=5000, temperature=80)], None, 8),
            ([], None, 8),
        ]:
            with self.subTest(rows=rows):
                readings = self.readings("30", "°C", outdoor_source="forecast",
                                        forecast_entity="weather.home",
                                        forecast_response={"weather.home": {"forecast": rows}})
                self.assertEqual(readings["outdoor_temperature"], celsius)
                self.assertEqual(readings["outdoor_valid"], celsius is not None)
                self.assertEqual(opening.render(readings=readings, temperature_positions=levels,
                                                fixed_opening_position=40), position)
                self.assertEqual(opening.render(readings=readings, temperature_positions=[],
                                                fixed_opening_position=40), 40)

    def test_warm_weather_uses_selected_outdoor_sensor(self):
        env = NativeEnvironment(undefined=StrictUndefined)
        active = env.from_string(self.bp["variables"]["warm_weather_active"])
        for outside, enabled, expected in [("21", True, True), ("20.9", True, False),
                                           ("23", False, False), ("unavailable", True, False)]:
            with self.subTest(outside=outside, enabled=enabled):
                readings = self.readings(outside, "°C")
                self.assertEqual(active.render(readings=readings, keep_open_in_warm_weather=enabled,
                                               warm_outdoor_threshold=21), expected)

    def test_warm_opening_still_requires_room_heat(self):
        env = NativeEnvironment(undefined=StrictUndefined)
        env.tests["is_state"] = lambda entity, state: state == "closed"
        sequence = self.bp["actions"][1]["repeat"]["sequence"]
        choose = next(action["choose"] for action in sequence if "choose" in action)
        conditions = [self.bp["conditions"][1], choose[1]["conditions"][0]]
        for condition in conditions:
            template = env.from_string(condition["value_template"])
            for room, expected in [(23, True), (18, False)]:
                with self.subTest(condition=condition["alias"], room=room):
                    readings = dict(temperature_valid=True, temperature=room)
                    candidates = env.from_string(self.loop["opening_windows"]).render(
                        readings=readings, ventilation_demand=True, periodic_due=False,
                        co2_override_demand=False, reopening_temperature=21, windows=["cover.test"],
                        resting_windows=["cover.test"], opening_position=0)
                    self.assertEqual(template.render(opening_windows=candidates, open_windows=[]), expected)

    def test_warm_weather_suppresses_air_closure_but_keeps_cold_protection(self):
        env = NativeEnvironment(undefined=StrictUndefined)
        template = env.from_string(self.loop["close_windows"])
        for warm, expected in [(True, ["cover.cold"]), (False, ["cover.cold", "cover.auto"])]:
            self.assertEqual(template.render(readings=dict(air_valid=True, recovered=True),
                                             automatic_windows=["cover.auto"], cold_close_windows=["cover.cold"],
                                             periodic_deadlines={}, periodic_close_windows=[],
                                             warm_weather_active=warm), expected)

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


class PeriodicVentilation(unittest.TestCase):
    class CoverStates(dict):
        def __call__(self, entity):
            return self[entity].state

    @classmethod
    def setUpClass(cls):
        cls.bp = load("air-quality-window-ventilation.yaml")
        cls.sequence = cls.bp["actions"][1]["repeat"]["sequence"]
        cls.loop = cls.sequence[1]["variables"]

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
        values.setdefault("manual_openings", [])
        result = self.env.from_string(template).render(**values)
        return ast.literal_eval(result.strip()) if isinstance(result, str) else result

    def test_only_clock_ticks_start_a_scheduled_cycle(self):
        template = self.bp["variables"]["periodic_due"]
        values = dict(periodic_ventilation_enabled=True, periodic_interval_minutes=120)
        slot = datetime(2026, 12, 9, 14, tzinfo=timezone.utc)
        self.env.globals.update(as_local=lambda value: value, as_timestamp=datetime.timestamp,
                                as_datetime=lambda v: slot if isinstance(v, (int, float))
                                else datetime.fromisoformat(v))
        source = self.bp["variables"]["schedule_time"]
        for trigger in ({}, {"id": "startup"}, {"id": "minute_tick", "now": slot}):
            stamp = self.render(source, trigger=trigger)
            self.assertEqual(self.render(template, schedule_time=stamp, **values),
                             trigger.get("id") == "minute_tick")
        stamp = slot.timestamp()
        slot = slot.replace(minute=1)
        self.assertFalse(self.render(template, schedule_time=stamp, **values))
        slot = slot.replace(minute=0, fold=1)
        self.assertFalse(self.render(template, schedule_time=stamp, **values))

    def test_resume_only_open_windows_inside_period_at_startup(self):
        env = NativeEnvironment(undefined=StrictUndefined, extensions=["jinja2.ext.loopcontrols"])
        initial = self.bp["actions"][0]["variables"]
        day = datetime(2026, 12, 20, 12, tzinfo=timezone.utc).timestamp()
        env.globals.update(as_timestamp=float, as_local=lambda slot: slot,
                           as_datetime=lambda v: datetime.fromtimestamp(v, timezone.utc)
                           if isinstance(v, int) else datetime.fromisoformat(v))
        for elapsed, trigger, enabled, periodic, opens, expected in (
            (0, "startup", True, True, ["cover.a"], day + 600),
            (599, "startup", True, True, ["cover.a"], day + 600),
            (600, "startup", True, True, ["cover.a"], None),
            (240, "minute_tick", True, True, ["cover.a"], None),
            (240, "startup", False, True, ["cover.a"], None),
            (240, "startup", True, False, ["cover.a"], None),
            (240, "startup", True, True, [], None),
        ):
            with self.subTest(elapsed=elapsed, trigger=trigger, opens=opens, enabled=enabled,
                              periodic=periodic):
                values = dict(trigger=dict(id=trigger), periodic_ventilation_enabled=periodic,
                              resume_periodic_on_start=enabled, open_windows=opens,
                              periodic_duration_minutes=10, periodic_interval_minutes=120,
                              now=lambda: day + elapsed)
                for key in ("resume_deadline", "automatic_windows", "periodic_deadlines"):
                    values[key] = env.from_string(initial[key]).render(**values)
                self.assertEqual(values["resume_deadline"], expected)
                self.assertEqual(values["periodic_deadlines"], {"cover.a": expected} if expected else {})

    def test_interval_continues_across_midnight(self):
        template = self.bp["variables"]["periodic_due"]
        self.env.globals.update(as_local=lambda value: value, as_datetime=lambda v: datetime.fromtimestamp(v, timezone.utc)
                                if isinstance(v, (int, float)) else datetime.fromisoformat(v))
        for date, expected in (("1970-01-01T23:20", True), ("1970-01-02T00:00", False),
                               ("1970-01-02T00:10", True)):
            self.assertEqual(self.render(
                template, schedule_time=datetime.fromisoformat(date).replace(tzinfo=timezone.utc).timestamp(),
                periodic_ventilation_enabled=True, periodic_interval_minutes=50,
            ), expected)

    def test_scheduled_run_only_opens_once_and_requires_all_windows_closed(self):
        self.assertTrue(self.render(self.loop["periodic_due"], scheduled_minute=True, schedule_minute=11, last_schedule_minute=10))
        self.assertFalse(self.render(self.loop["periodic_due"], scheduled_minute=True, schedule_minute=11, last_schedule_minute=11))
        self.windows["cover.first"].state = "open"
        self.assertEqual(self.render(
            self.loop["opening_windows"], windows=list(self.windows), periodic_due=True,
            ventilation_demand=False, co2_override_demand=False, reopening_temperature=22,
            readings=dict(temperature_valid=True, temperature=23),
        ), [])

    def test_schedule_only_increases_reported_positions(self):
        first, second = self.windows
        self.windows[first].state = self.windows[second].state = "open"
        for current, expected in [(10, [first]), (35, []), (70, []), (None, [])]:
            with self.subTest(current=current):
                self.env.globals["state_attr"] = lambda entity, attr: current if entity == first else 80
                self.assertEqual(self.render(
                    self.loop["opening_windows"], windows=list(self.windows), periodic_due=True,
                    ventilation_demand=False, reopening_temperature=22, opening_position=35,
                    closing_position=0, positionable_windows=list(self.windows),
                    readings=dict(temperature_valid=True, temperature=23),
                ), expected)

    def test_periodic_mode_can_run_without_air_quality_sensors(self):
        condition = self.bp["conditions"][0]["value_template"]
        values = dict(windows=list(self.windows), co2_entities=[], tvoc_entities=[],
                      reopening_temperature=22, minimum_temperature=20)
        self.assertTrue(self.render(condition, periodic_ventilation_enabled=True, **values))
        self.assertFalse(self.render(condition, periodic_ventilation_enabled=False, **values))

    def test_periodic_opening_still_requires_room_heat(self):
        opening = next(action["choose"][1] for action in self.sequence if "choose" in action)
        for condition in (self.bp["conditions"][1], opening["conditions"][0]):
            for room, expected in [(22, True), (21, False)]:
                with self.subTest(condition=condition["alias"], room=room):
                    candidates = self.render(
                        self.loop["opening_windows"], windows=list(self.windows), periodic_due=True,
                        ventilation_demand=False, co2_override_demand=False, reopening_temperature=22,
                        readings=dict(temperature_valid=True, temperature=room),
                    )
                    self.assertEqual(self.render(condition["value_template"], windows=list(self.windows),
                                                 opening_windows=candidates), expected)

    def test_high_co2_can_start_and_repeat_a_cold_cycle_after_the_pause(self):
        values = dict(windows=list(self.windows), reopening_temperature=22, minimum_temperature=20,
                      cold_ventilation_pause=60,
                      readings=dict(temperature_valid=True, temperature=19,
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
                                co2_high=co2_high)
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

    def test_manual_opening_releases_cycle_and_restarts_cold_delay(self):
        window = next(iter(self.windows))
        self.windows[window].state = "open"
        position = 16
        self.env.globals["state_attr"] = lambda entity, attr: position
        values = dict(
            automatic_open_positions={window: 15}, settled_openings=[], open_windows=[window],
            automatic_windows=[window], periodic_deadlines={window: self.now},
            readings=dict(temperature_valid=True, temperature=19, air_valid=True, recovered=True),
            cold_since={window: self.now - 600}, minimum_temperature=20, cold_close_delay=5,
            ventilation_demand=False, warm_weather_active=False,
        )
        self.assertEqual(self.render(self.loop["manual_openings"], **values), [])
        values["settled_openings"] = self.render(self.loop["settled_openings"], **values)
        self.assertEqual(values["settled_openings"], [window])
        self.windows[window].state = "opening"
        self.assertEqual(self.render(self.loop["manual_openings"], **values), [window])

        self.windows[window].state = "open"
        position = 20
        for key in ("manual_openings", "periodic_deadlines", "automatic_windows",
                    "cold_since", "cold_close_windows", "periodic_close_windows", "close_windows"):
            values[key] = self.render(self.loop[key], **values)
        self.assertEqual(values["manual_openings"], [window])
        self.assertEqual(values["periodic_deadlines"], {})
        self.assertEqual(values["automatic_windows"], [])
        self.assertEqual(values["cold_since"], {window: self.now})
        self.assertEqual(values["close_windows"], [])

        self.now += 300
        values["cold_close_windows"] = self.render(self.loop["cold_close_windows"], **values)
        self.assertEqual(self.render(self.loop["close_windows"], **values), [window])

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
        self.assertEqual(self.render(wait["timeout"]["seconds"], periodic_ventilation_enabled=False,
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
            readings=dict(temperature_valid=True, temperature=23),
            reopening_temperature=22,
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

    def test_widened_window_finish_position(self):
        close, opening = next(action["choose"] for action in self.sequence if "choose" in action)
        window = "cover.first"
        self.windows[window].state = "open"
        self.env.globals["state_attr"] = lambda entity, attr: 15
        steps = opening["sequence"][0]["repeat"]["sequence"]
        capture = next(step["variables"]["original_positions"] for step in steps
                       if "original_positions" in step.get("variables", {}))
        steps = close["sequence"][0]["repeat"]["sequence"]
        finish = next(step["variables"] for step in steps if "target_position" in step.get("variables", {}))
        for mode, cold, expected in [("restore", False, 15), ("close", False, 0),
                                     ("restore", True, 5), ("configured", False, 5)]:
            values = dict(repeat=dict(item=window), periodic_due=True, opening_position=40,
                          closing_position=5, automatic_windows=[], original_positions={},
                          widened_window_finish=mode, cold_close_windows=[window] if cold else [])
            values["original_positions"] = self.render(capture, **values)
            values["finish_widened"] = self.render(finish["finish_widened"], **values)
            self.assertEqual(self.render(finish["target_position"], **values), expected)

    def test_percentage_commands_and_legacy_fallback(self):
        close, open_ = next(action["choose"] for action in self.sequence if "choose" in action)
        close_steps = close["sequence"][0]["repeat"]["sequence"]
        open_steps = open_["sequence"][0]["repeat"]["sequence"]
        close_service = next(step["default"][0] for step in close_steps if "default" in step)
        open_service = next(step for step in open_steps if step.get("target"))
        partial = next(step["variables"]["partial_close"] for step in close_steps
                       if "partial_close" in step.get("variables", {}))
        window = next(iter(self.windows))
        for position, supported, expected in ((35, True, True), (35, False, False),
                                              (None, True, False), (5, True, False)):
            with self.subTest(position=position, supported=supported):
                self.env.globals["state_attr"] = lambda entity, attr: position
                enabled = self.render(
                    partial, repeat=dict(item=window), target_position=10, finish_widened=False,
                    positionable_windows=[window] if supported else [],
                )
                self.assertEqual(enabled, expected)
                expected_action = "cover.set_cover_position" if expected else "cover.close_cover"
                expected_data = {"position": 10} if expected else {}
                values = dict(partial_close=enabled, target_position=10)
                self.assertEqual(self.env.from_string(close_service["action"]).render(**values), expected_action)
                self.assertEqual(self.render(close_service["data"], **values), expected_data)

        for position, action, data in ((35, "cover.set_cover_position", {"position": 35}),
                                       (0, "cover.open_cover", {})):
            self.assertEqual(self.env.from_string(open_service["action"]).render(opening_position=position), action)
            self.assertEqual(self.render(open_service["data"], opening_position=position), data)


if __name__ == "__main__":
    unittest.main()
