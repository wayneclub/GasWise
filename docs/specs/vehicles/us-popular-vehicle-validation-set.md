# US Popular Vehicle Validation Set (2025)

> Status: current. Last updated: 2026-12-13.

## Purpose & Methodology

Defines a reproducible vehicle-matching validation set covering the top 10 US light-vehicle brands by 2025 full-year sales and top 5 nameplates per brand (50 core pairs), plus luxury supplements. Sources prioritize OEM year-end releases/SEC filings, then PR Newswire, then Automotive News/secondary transcriptions.

## Top 10 Brands × 5 Nameplates (2025 US Sales)

| Rank | Brand | 2025 Sales | Nameplates | Primary Source |
|---:|---|---:|---|---|
| 1 | Toyota | 2,147,811 | RAV4, Camry, Tacoma, Corolla, Tundra | [Toyota 2025](https://pressroom.toyota.com/toyota-motor-north-america-reports-2025-u-s-sales-results/) |
| 2 | Ford | 2,097,256 | F-Series, Explorer, Transit, Maverick, Bronco | [Ford SEC Exhibit](https://www.sec.gov/Archives/edgar/data/37996/000003799626000002/exhibit99q42025salesrele.htm) |
| 3 | Chevrolet | 1,829,235 | Silverado, Equinox, Trax, Traverse, Tahoe | [GM 2025](https://news.gm.com/home.detail.html/Pages/news/us/en/2026/jan/0105-gmsales.html) |
| 4 | Honda | 1,297,144 | CR-V, Civic, Accord, HR-V, Pilot | [Honda 2025](https://hondanews.com/en-US/honda-automobiles/releases/release-cf005034e20eb27505fd8e6bbb00c075-american-honda-rides-record-sales-of-light-trucks-and-electrified-models-to-post-sales-increase-in-2025) |
| 5 | Hyundai | 901,686 | Tucson, Elantra, Santa Fe, Palisade, Kona | [Hyundai PR](https://www.prnewswire.com/news-releases/hyundai-motor-america-achieves-record-december-and-fifth-consecutive-year-of-record-retail-sales-302652033.html) |
| 6 | Nissan | 873,307 | Rogue, Sentra, Kicks, Pathfinder, Altima | [Nissan 2025](https://usa.nissannews.com/en-US/releases/nissan-group-reports-2025-calendar-year-and-2025-fourth-quarter-us-sales) |
| 7 | Kia | 852,155 | Sportage, K4 / Forte, Telluride, Sorento, K5 | [Kia 2025](https://www.kiamedia.com/us/en/media/pressreleases/24209/kia-america-postshighest-ever-annual-sales-in-company-history) |
| 8 | GMC | 652,394 | Sierra, Yukon, Terrain, Acadia, Canyon | [GM Deliveries](https://investor.gm.com/static-files/23adce96-ea26-4a6e-82dd-68a0042df51c) |
| 9 | Subaru | 643,591 | Crosstrek, Forester, Outback, Ascent, Impreza | [Subaru PR](https://www.prnewswire.com/news-releases/subaru-of-america-reports-december-2025-and-year-end-sales-results-302652830.html) |
| 10 | Jeep | 593,401 | Grand Cherokee, Wrangler, Compass, Gladiator, Wagoneer | [FCA US PR](https://www.prnewswire.com/news-releases/fca-us-fourth-quarter-total-sales-increase-4-year-over-year-reports-full-year-2025-us-sales-results-302652833.html) |

## Luxury Supplement

- **Mercedes-Benz**: GLC, GLE, G-Class, GLA, CLE ([MBUSA 2025](https://media.mbusa.com/news/mercedes-benz-usa-reports-2025-year-over-year-retail-sales-growth)) — must support `Benz`, `Mercedes`, and `Mercedes-Benz` aliases.
- **BMW**: X3, X5, 4 Series, 3 Series, X7 ([BMW NA 2025](https://www.press.bmwgroup.com/usa/article/detail/T0454803EN_US/bmw-of-north-america-reports-full-year-2025-u-s-sales-results?language=en_US)) — `3 Series` / `4 Series` expand to EPA models (`330i`/`M340i`/`M3`, `430i`/`M440i`/`M4`) for user confirmation.

## Matching Invariants & Known Limits

1. Punctuation/spacing variants (`F-150`/`F150`, `CR-V`/`CRV`, `HR-V`/`HRV`) must resolve, while year constraints prevent cross-generation MPG leaks.
2. Anti-collision rules: `Bronco` ≠ `Bronco Sport`, `Equinox` ≠ `Equinox EV`, `Yukon` ≠ `Yukon XL`, `Wagoneer` ≠ `Grand Wagoneer`, `Corolla` ≠ `Corolla Cross`.
3. `K4 / Forte` preserves both aliases; `F-Series` expands to `F-150` / `F-250/350` etc.
4. Gasoline, diesel, hybrid, PHEV, and EV remain strictly separated; unsupported EV/PHEV/FCEV candidates return `no_match` / `vehicle_powertrain_not_supported` rather than fabricating MPG.
5. `2025 Ford Transit` is absent from the EPA light-duty catalog and must explicitly report unavailable.

## Verification Command

Run from `backend/`:

```sh
uv run python ../scripts/smoke/check_popular_vehicle_catalog.py
```
