# Lighting by occupancy

[Import the blueprint](https://github.com/eldarsudden/ha-blueprints/blob/master/occupancy-auto-off.yaml).

Select the zone's occupancy sensor and optional illuminance sensor. Choose
individual **Lights**, entire **Areas**, or both. Add any lights that should
remain untouched to **Exclude lights**. Exclusions apply to brightness changes,
automatic turn-on and delayed shutoff. Area membership is resolved each time the
automation runs. If an opaque group controls an excluded member, exclude the
group as well and select its individual members instead.

Then configure the two lighting sections.

## Lighting when vacant

- **Vacancy brightness:** e.g. 20%.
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
- **Brightness transition (both states):** e.g. 2 seconds.
- **Maximum illuminance:** optional; only prevents
  automatic turn-on of off lights. Already-on lights can still adjust.
- **Brightness by illuminance (both states):** optional shared table.

Example:

| Minimum illuminance | Occupied brightness | Vacant brightness |
| --- | --- | --- |
| 0 lx | 70% | 20% |
| 50 lx | 50% | 10% |

Each state uses the highest threshold at or below the reading that has a value
for that state. Leave either brightness blank if a threshold only applies to
the other state. When no level matches or the sensor reading is invalid, use the
fixed occupied or vacancy brightness. A brightness of 0 skips brightness
adjustment; if turn-on is enabled, off lights use their usual brightness.
Smooth transitions depend on the light integration.

## Updating an existing automation

This simplified layout replaces the separate light targets and old illuminance
tables. Reconfigure the automation after updating the blueprint; select the
shared light list once, set the two brightness values, and choose whether to
turn on off lights and whether to turn off after the delay.
