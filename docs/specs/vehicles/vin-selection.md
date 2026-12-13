# VIN Decoding & EPA Configuration Matching

> Status: current. Last updated: 2026-12-13.

VIN decoding uses the official **NHTSA vPIC** API (`DecodeVINValuesBatch`) with no local VIN database, no paid third-party key, and no Google API key. NHTSA rate limits apply. References: [NHTSA vPIC API](https://vpic.nhtsa.dot.gov/api/), [NHTSA Downloads](https://vpic.nhtsa.dot.gov/Downloads).

## GasWise API

`POST /v1/vehicles/vin` (Bearer authentication required):

```json
{
  "vin": "17-CHAR-ASCII-VIN",
  "model_year": 2018
}
```

- `model_year` is optional (recommended when known to avoid NHTSA year-cycle ambiguity).
- Accepts 17 ASCII characters excluding `I`, `O`, `Q`; lowercase input is normalized to uppercase.
- Coverage spans supported US EPA models from 1984 onward; non-US or unmatched VINs may return `no_match`.

## Resolution Flow

1. Submit the single VIN to NHTSA `DecodeVINValuesBatch`.
2. Verify returned VIN identity, decode error codes, and check digit; incomplete decodes are not treated as resolved configurations.
3. Match make, model year, model, series, and trim against the EPA catalog, pruning incompatible body style, displacement, cylinder count, drivetrain, and transmission candidates.
4. Return `vehicle.id`, MPG, and fuel recommendation only when a single compatible EPA configuration remains.
5. When multiple compatible configurations remain, return `choices`; callers re-submit the same VIN with `vehicle_id` to confirm (compatible with the decoded fields).

EPA matching inspects at most 5 models and 10 option details; queries exceeding those bounds fall back to text selection (`/v1/vehicles/resolve`). `upstream_calls` reports logical NHTSA and EPA operations (EPA metadata cache hits require zero HTTP calls; VIN decodes are not cached). Failed NHTSA or EPA calls are not retried and have no paid fallback.

## Response Statuses

| Status | Meaning |
| --- | --- |
| `resolved` | Unique EPA configuration consistent with decoded VIN fields |
| `needs_input` | Multiple compatible configurations; caller confirmation required |
| `partial` | Incomplete decode, missing key fields, or failed check digit |
| `no_match` | No reliable EPA match; use text vehicle selection |
| `unsupported` | EV, PHEV, unsupported fuel, or outside EPA catalog scope |

## Privacy & Boundaries

- Decoded results are not an OEM build sheet; missing options or drivetrains are never fabricated.
- NHTSA does not supply MPG or minimum octane; MPG and fuel grade come from EPA records, while manufacturer minimum AKI remains unverified unless OEM rules apply.
- VINs are sent in POST bodies (never URL query parameters) and masked to the last 4 characters in successful responses; the backend does not log or persist VIN history, and smart snapshots store only the resolved EPA vehicle record.
