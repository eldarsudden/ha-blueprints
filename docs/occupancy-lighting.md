# Lighting by occupancy

[Import the blueprint](https://github.com/eldarsudden/ha-blueprints/blob/master/occupancy-auto-off.yaml).

## Adjust light without turning it off

Select the zone's occupancy sensor and configure:

- **Lighting when vacant → Lights to dim when vacant:** select the dimmable lights.
- **Lighting when occupied → Restore brightness when occupied:** enable.
- **Brightness and transitions → Occupied brightness:** e.g. 70%.
- **Brightness and transitions → Vacancy brightness:** e.g. 20%.
- **Brightness and transitions → Brightness transition:** e.g. 2 seconds.

**Turn on lights that are off** controls whether the automation can turn on
lights that are currently off. It is disabled by default. When enabled with
restoration enabled, leave the optional turn-on target empty to reuse the vacancy
dimming lights, or select a separate target. Automatic turn-on still respects
the maximum illuminance threshold. Leave **Lights to turn off when vacant** empty if the
lights should remain dimmed indefinitely. Otherwise, they turn off after the
configured vacancy delay, and returning before that cancels the pending shutoff.
Restoring brightness on arrival is independent of the maximum illuminance for
automatic turn-on because light that is already on can contribute to the lux
reading. Smooth transitions depend on the light integration.

## Optional brightness by illuminance

Use a single table in **Brightness and transitions**:

| Minimum illuminance | Occupied brightness | Vacant brightness |
| --- | --- | --- |
| 0 lx | 70% | 20% |
| 50 lx | 50% | 10% |

Each state uses the highest threshold at or below the reading that has a value
for that state. Leave either brightness blank if a threshold only applies to
the other state. When no level matches or the sensor reading is invalid, use the
fixed occupied or vacancy brightness above. A fixed occupied brightness of 0
leaves the usual automatic turn-on behavior unchanged and does not restore
already-on lights without a matching table entry.

## Existing automations

The existing separate tables are retained under **Legacy illuminance tables**.
They continue to work if the new unified table is empty, so reimporting does not
require immediate migration. To migrate, copy the old thresholds into the shared
table, filling in the corresponding occupied and vacant values. A nonempty
shared table replaces both legacy tables.
