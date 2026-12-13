# Fuel Consumption Model Research & Implementation

> Status: current. Last updated: 2026-12-13.

Scope: gasoline, diesel, and non-plug-in hybrid vehicles (EVs and charging stations are out of scope).

## Implemented Model (`distance_fuel_balance_v1`)

GasWise uses a **road-distance fuel-balance model with optional full-to-full user calibration**, paired with automatic EPA vehicle baselines ([vehicle API](../../specs/vehicles/vehicle-fuel-baseline.md)):

```text
Calibrated MPG = Σ full-cycle distance / Σ full-cycle consumed gallons
F(route) = road distance / Calibrated MPG  (or explicit MPG / EPA combined MPG; 20 MPG fallback with warning)
ΔF = max(0, F(via station) − F(baseline))
```

- Calibration uses **total miles / total gallons** (never an arithmetic mean of per-fill MPG).
- `fuel_cycles` accepts up to 30 same-vehicle, non-overlapping full-to-full records (`distance_miles`, `consumed_gallons`). Purchased `gallons` and historical `consumed_gallons` are distinct.
- Negative route-distance deltas are clamped to zero; identical consumption rates are assumed for baseline and via-station routes. Traffic duration affects time cost only (no invented congestion/grade/weather fuel multiplier).
- Responses expose `route_fuel_gallons`, `baseline_fuel_gallons`, `fuel_model` (version, calibration count, assumptions), and `mpg_used`. `/v1/smart/rerank` supports calibration updates with zero upstream calls (`fuel_cycles: []` clears calibration).

## Evaluated Literature & Future Candidates

| Model | Estimation Approach | Required Inputs | Status in GasWise |
| --- | --- | --- | --- |
| RouteE-Powertrain | Segment features → pretrained energy model | Vehicle model, link miles/speed/grade | Candidate once segment speed/grade are available ([NLR](https://www.nlr.gov/transportation/route-energy-prediction-model), [repo](https://github.com/NatLabRockies/routee-powertrain)) |
| FASTSim | Drive-cycle powertrain simulation | Vehicle params, time-series speed/grade | Calibration/training reference ([repo](https://github.com/NatLabRockies/fastsim)) |
| VT-CPFM | Tractive power → instantaneous fuel rate | Speed, acceleration, grade, mass, drag | Physics cross-check ([DOI](https://doi.org/10.1016/j.trd.2011.05.008)) |
| VT-Micro | Nonlinear regression on 1 Hz speed/accel | Second-by-second GPS/OBD trajectory | Not usable without 1 Hz telemetry |
| EPA MOVES5 | Operating-mode, temp, and A/C adjustments | Operating-mode distribution, weather, A/C | Reference boundary only; EPA combined MPG already embeds test-cycle A/C & cold-temp factors |
| Gas Station Problem | Graph refuel optimization with tank limits | Tank capacity, remaining fuel, link costs | Future fill-to-full / multi-stop scope ([UMD](https://www.cs.umd.edu/projects/gas/)) |

Note on RouteE Python compatibility: `routee-powertrain` declares `>=3.10,<3.14` while GasWise runs Python 3.12+/3.14 locally; any future prototype should run in an isolated environment and be evaluated on real trip MAE/bias rather than published NRMSE benchmarks alone.

## Current Backend Input Availability

| Input | Current State | Usable for Advanced Models? |
| --- | --- | --- |
| Station prices, source, payment, report time | Available | Cost/eligibility only |
| Origin, station, destination coordinates | Available | Route queries |
| Baseline & via-station total road miles | Available | Supports `distance_fuel_balance_v1` |
| Total traffic duration & basis | Available | Time cost only (not 1 Hz speed) |
| Vehicle year/make/model/engine/drive/MPG | Available via EPA catalog | Supplies baseline MPG; lacks full powertrain params |
| Per-link distance, speed, road class, grade | Not extracted / unavailable | Required before enabling RouteE |
| Ambient temp, A/C state, tank capacity/level | Not integrated | Future scenario/fill-to-full work |
