# Lighting by occupancy

[Import the blueprint](https://github.com/eldarsudden/ha-blueprints/blob/master/occupancy-auto-off.yaml).

Select the zone's occupancy sensor and optional illuminance sensor. Under
**Lighting targets**, use **Add target** to select individual lights and areas
together. Use **Exclude target** in the same picker to leave lights out of
brightness changes, automatic turn-on and delayed shutoff. Area membership is
resolved each time the automation runs. If an opaque group controls an excluded
member, exclude the group as well and select its individual members instead.

Set **Brightness transition (both states)** for both occupied and vacant
lighting. The default is 2 seconds.

Turn on **Adjust brightness by illuminance** in the shared settings to use the
lux table. The switch is off by default. Expand **Brightness by illuminance
(both states)** to edit these starting levels.

| Minimum illuminance | Occupied brightness | Vacant brightness |
| --- | --- | --- |
| 0 lx | 1% | 1% |
| 5 lx | 15% | 3% |
| 25 lx | 50% | 10% |
| 75 lx | 100% | 20% |

Each state uses the highest threshold at or below the reading that has a value
for that state. Leave either brightness blank if a threshold only applies to
the other state. When no level matches or the sensor reading is invalid, use the
fixed occupied or vacancy brightness. A brightness of 0 skips brightness
adjustment; if turn-on is enabled, off lights use their usual brightness.
Smooth transitions depend on the light integration.

To turn on lights that are off in daylight, enable **Turn on lights that are
off** and set **Maximum illuminance for turning on lights** above the room's
daytime reading. The default 100 lx cutoff still applies to automatic turn-on.

## Lighting when vacant

- **Vacancy brightness:** e.g. 20%.
- **Vacancy confirmation before dimming** defaults to 1 second so brief sensor
  changes do not start a fade. Set it to 0 for immediate dimming.
- **Turn off lights after delay:** leave disabled for dimming without shutoff.
  Enable to switch off the same lights after the configured vacancy delay.
- **Vacancy delay:** sets the wait before shutoff and additional actions.

A vacancy brightness of 0 skips dimming. Lights that are off or already dimmer
are not turned on or brightened when the zone becomes vacant. Returning to the
zone before the delay ends cancels the pending shutoff.

## Lighting when occupied

- **Occupied brightness:** e.g. 70%.
- **Turn on lights that are off:** enable if the same lights should also turn on
  as you enter. Disable to adjust only lights that are already on.
- **Maximum illuminance:** optional; only prevents
  automatic turn-on of off lights. Already-on lights can still adjust.

## Updating an existing automation

The **Lighting targets** field replaces **Lights**, **Areas** and **Exclude
lights**. After updating the blueprint, reselect the lights, areas and
exclusions in the new picker before saving the automation.

If you already use a lux table, turn on **Adjust brightness by illuminance**
after updating to continue using your saved levels.
