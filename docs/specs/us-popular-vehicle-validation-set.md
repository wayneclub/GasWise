# 美國熱門車型配對驗證集（2025）

> Status: current. Last updated: 2026-12-13.

更新日期：2026-10-21

## 用途與方法

此文件定義一組可重複執行的 GasWise 車型配對驗證集。範圍是 2025 曆年（目前最新的完整年度）美國新輕型車銷量最高的 10 個**品牌**，每品牌取美國銷量最高的 5 個 nameplate，共 50 組。輕型車包含乘用車、SUV、pickup 與 van；這是美國業界年度銷售報告常用口徑，不代表道路保有量。

品牌排名以各車廠公布資料彙整表交叉核對；2025 前十依序為 Toyota、Ford、Chevrolet、Honda、Hyundai、Nissan、Kia、GMC、Subaru、Jeep。[品牌排名與銷量彙整](https://www.best-selling-cars.com/usa/2025-full-year-usa-top-light-vehicle-and-car-manufacturers-and-brands/)

證據優先順序：

1. 車廠官方美國年終銷售表、官方 newsroom 或向 SEC 提交的附件。
2. 車廠透過 PR Newswire 發布的年終表。
3. 若官方網頁只公布摘要或附件不易直接解析，使用 Automotive News／專業銷售資料站轉錄的官方表，並明確標記為「次級轉錄」。

「熱門」只用 2025 全年銷量排序，不以評論、搜尋熱度或主觀推薦決定。油電、PHEV、EV 若由原廠併入同一 nameplate，測試時也視為同一 model family；配對引擎仍必須再利用年份、trim、drive、fuel type 等欄位選到正確 EPA 車輛，不可只憑 nameplate 猜定單一油耗。

## 50 組核心測試資料

| 品牌排名 | 品牌 | 品牌 2025 銷量 | 品牌內排名 | 測試 nameplate | 證據層級與來源 |
|---:|---|---:|---:|---|---|
| 1 | Toyota | 2,147,811 | 1 | RAV4 | 官方：[Toyota 2025 年終報告](https://pressroom.toyota.com/toyota-motor-north-america-reports-2025-u-s-sales-results/)；[官方 PDF](https://pressroom.toyota.com/?generate_pdf=111902) |
| 1 | Toyota | 2,147,811 | 2 | Camry | 同上 |
| 1 | Toyota | 2,147,811 | 3 | Tacoma | 同上 |
| 1 | Toyota | 2,147,811 | 4 | Corolla | 同上 |
| 1 | Toyota | 2,147,811 | 5 | Tundra | 同上；排序交叉核對：[2025 Toyota 分車型表](https://www.best-selling-cars.com/usa/2025-full-year-usa-toyota-and-lexus-car-sales-by-model/) |
| 2 | Ford | 2,097,256 | 1 | F-Series | 官方 SEC 附件：[Ford Q4/2025 sales release](https://www.sec.gov/Archives/edgar/data/37996/000003799626000002/exhibit99q42025salesrele.htm) |
| 2 | Ford | 2,097,256 | 2 | Explorer | 同上 |
| 2 | Ford | 2,097,256 | 3 | Transit | 同上 |
| 2 | Ford | 2,097,256 | 4 | Maverick | 同上 |
| 2 | Ford | 2,097,256 | 5 | Bronco | 同上；注意 Bronco 與 Bronco Sport 是不同 nameplate |
| 3 | Chevrolet | 1,829,235 | 1 | Silverado | 官方：[GM 2025 年終報告](https://news.gm.com/home.detail.html/Pages/news/us/en/2026/jan/0105-gmsales.html)、[GM deliveries 表](https://investor.gm.com/static-files/23adce96-ea26-4a6e-82dd-68a0042df51c) |
| 3 | Chevrolet | 1,829,235 | 2 | Equinox | 同上；汽油 Equinox 與 Equinox EV 是不同 powertrain family，不可互配 |
| 3 | Chevrolet | 1,829,235 | 3 | Trax | 同上 |
| 3 | Chevrolet | 1,829,235 | 4 | Traverse | 同上 |
| 3 | Chevrolet | 1,829,235 | 5 | Tahoe | 同上 |
| 4 | Honda | 1,297,144 | 1 | CR-V | 官方：[Honda 2025 年終報告](https://hondanews.com/en-US/honda-automobiles/releases/release-cf005034e20eb27505fd8e6bbb00c075-american-honda-rides-record-sales-of-light-trucks-and-electrified-models-to-post-sales-increase-in-2025)、[Honda Digital FactBook 分車型表](https://hondanews.com/en-US/releases/digital-factbook-north-america-sales) |
| 4 | Honda | 1,297,144 | 2 | Civic | 同上 |
| 4 | Honda | 1,297,144 | 3 | Accord | 同上 |
| 4 | Honda | 1,297,144 | 4 | HR-V | 同上 |
| 4 | Honda | 1,297,144 | 5 | Pilot | 同上 |
| 5 | Hyundai | 901,686 | 1 | Tucson | 官方發布：[Hyundai 2025 年終新聞稿](https://www.prnewswire.com/news-releases/hyundai-motor-america-achieves-record-december-and-fifth-consecutive-year-of-record-retail-sales-302652033.html) |
| 5 | Hyundai | 901,686 | 2 | Elantra | 同上；分車型排序交叉核對：[Automotive News 年終 nameplate 表](https://s3-prod.automobilwoche.de/Datacenter-Files-Arc-AMW/AutomotiveNews/2025/USA-Neuzulassungen-Dezember-2025.pdf) |
| 5 | Hyundai | 901,686 | 3 | Santa Fe | 同上 |
| 5 | Hyundai | 901,686 | 4 | Palisade | 同上 |
| 5 | Hyundai | 901,686 | 5 | Kona | 同上 |
| 6 | Nissan | 873,307 | 1 | Rogue | 官方：[Nissan 2025 年終銷售表](https://usa.nissannews.com/en-US/releases/nissan-group-reports-2025-calendar-year-and-2025-fourth-quarter-us-sales) |
| 6 | Nissan | 873,307 | 2 | Sentra | 同上 |
| 6 | Nissan | 873,307 | 3 | Kicks | 同上 |
| 6 | Nissan | 873,307 | 4 | Pathfinder | 同上 |
| 6 | Nissan | 873,307 | 5 | Altima | 同上 |
| 7 | Kia | 852,155 | 1 | Sportage | 官方：[Kia 2025 年終銷售表](https://www.kiamedia.com/us/en/media/pressreleases/24209/kia-america-postshighest-ever-annual-sales-in-company-history) |
| 7 | Kia | 852,155 | 2 | K4 / Forte | 同上；原廠年終表合併 K4/Forte，配對測試必須分別保留兩個 alias |
| 7 | Kia | 852,155 | 3 | Telluride | 同上 |
| 7 | Kia | 852,155 | 4 | Sorento | 同上 |
| 7 | Kia | 852,155 | 5 | K5 | 同上 |
| 8 | GMC | 652,394 | 1 | Sierra | 官方：[GM 2025 年終報告](https://news.gm.com/home.detail.html/Pages/news/us/en/2026/jan/0105-gmsales.html)、[GM deliveries 表](https://investor.gm.com/static-files/23adce96-ea26-4a6e-82dd-68a0042df51c) |
| 8 | GMC | 652,394 | 2 | Yukon | 同上；Yukon/Yukon XL 可視 UI 搜尋 alias，但 EPA variant 不可合併 |
| 8 | GMC | 652,394 | 3 | Terrain | 同上 |
| 8 | GMC | 652,394 | 4 | Acadia | 同上 |
| 8 | GMC | 652,394 | 5 | Canyon | 同上 |
| 9 | Subaru | 643,591 | 1 | Crosstrek | 官方發布：[Subaru 2025 年終新聞稿](https://www.prnewswire.com/news-releases/subaru-of-america-reports-december-2025-and-year-end-sales-results-302652830.html) |
| 9 | Subaru | 643,591 | 2 | Forester | 同上 |
| 9 | Subaru | 643,591 | 3 | Outback | 同上 |
| 9 | Subaru | 643,591 | 4 | Ascent | 同上 |
| 9 | Subaru | 643,591 | 5 | Impreza | 同上 |
| 10 | Jeep | 593,401 | 1 | Grand Cherokee | FCA US 官方發布：[2025 年終銷售報告](https://www.prnewswire.com/news-releases/fca-us-fourth-quarter-total-sales-increase-4-year-over-year-reports-full-year-2025-us-sales-results-302652833.html)；分車型排序交叉核對其年終表的[次級轉錄](https://top100sales.com/lists/us-best-selling-vehicles-2025/) |
| 10 | Jeep | 593,401 | 2 | Wrangler | 同上 |
| 10 | Jeep | 593,401 | 3 | Compass | 同上 |
| 10 | Jeep | 593,401 | 4 | Gladiator | 同上 |
| 10 | Jeep | 593,401 | 5 | Wagoneer | 同上；Wagoneer 與 Grand Wagoneer 必須保留不同 model token |

## 預期的配對驗證規則

每一列至少應驗證以下行為，而不是只驗證搜尋有結果：

1. 品牌與 nameplate 能找到候選車型，且第一頁候選不混入其他品牌。
2. 輸入常見標點與空白變體仍能配對，例如 `F-150`、`F150`、`F Series`，`CR-V`、`CRV`，`HR-V`、`HRV`。
3. 年份必須限制 EPA 候選；不得把同名但不同世代的油耗直接套用。
4. 汽油、diesel、hybrid、PHEV、EV 必須分開。純 EV 沒有 MPG 時，不能偽造 MPG；若產品只支援液體燃料，應清楚回報不適用。
5. AWD/4WD/2WD、引擎排量、汽缸數或 transmission 有多個候選時，系統應要求確認，或回傳估算範圍與低信心，不得靜默任選。
6. 系統保存 EPA vehicle ID、model year、make、model、trim、drive、fuel type 與來源，不只保存顯示文字。
7. alias 只能改善召回率，不能消除差異：`K4/Forte`、`Bronco/Bronco Sport`、`Equinox/Equinox EV`、`Yukon/Yukon XL`、`Wagoneer/Grand Wagoneer` 都是特別的反誤配案例。

## 使用者指定的豪華品牌補充集

這 10 組是前十品牌之外的補充，不混入前述品牌排名：

| 品牌 | 測試車系 | 2025 美國市場依據 |
|---|---|---|
| Mercedes-Benz | GLC、GLE、G-Class、GLA、CLE | [Mercedes-Benz USA 2025 年終報告](https://media.mbusa.com/news/mercedes-benz-usa-reports-2025-year-over-year-retail-sales-growth)明確指出 GLE、GLC、G-Class、GLA、CLE 的年度需求或成長；原廠未公布逐車系完整銷量表，因此這五組是「原廠點名的熱門／成長車系」，不宣稱精確前五排序。 |
| BMW | X3、X5、4 Series、3 Series、X7 | [BMW of North America 2025 年終報告](https://www.press.bmwgroup.com/usa/article/detail/T0454803EN_US/bmw-of-north-america-reports-full-year-2025-u-s-sales-results?language=en_US)及其[官方分車系銷量附件](https://www.press.bmwgroup.com/usa/article/attachment/T0454803EN_US/642259)；依 2025 YTD 數量排序為 X3、X5、4 Series、3 Series、X7。 |

Mercedes-Benz 必須測 `Benz`、`Mercedes` 與 `Mercedes-Benz` 品牌別名；BMW 的 `3 Series`、`4 Series` 是市場車系名稱，EPA 目錄使用 `330i`／`M340i`／`M3`、`430i`／`M440i`／`M4` 等型號，解析器只能展開成候選，仍須由使用者確認實際車款。

## 已知限制

- 這是「2025 新車銷量」驗證集，不是全美道路存量。若目標是覆蓋現役車齡，還應再加入 5、10、15 年前的熱門世代與已停產 nameplate。
- 品牌總量排名的彙整站明示其數字來自各車廠，但不同車廠對 sales、deliveries、fleet 的定義可能不同；這不影響同一品牌內挑選五個測試 nameplate，但不適合拿來做精細市場占有率推論。
- GM 官方提供可下載的 deliveries 附件，主新聞頁沒有完整 HTML model table；Chevrolet/GMC 的排序以該官方附件為準。
- Hyundai 年終新聞稿可證實年度紀錄與主要熱門車型，但易讀的完整排序採 Automotive News 對原廠表的轉錄交叉核對。
- Jeep 應以 Stellantis/FCA 年終附件為準；若 CI 無法取得官方頁面，次級轉錄只可作測試資料快照，不能標為官方 API。
- `F-Series` 是系列彙總，不是單一 EPA model；實際匹配必須拆成 F-150、F-150 Lightning、F-250/350 等。Transit 也必須區分動力與車身配置。
- 2025 Ford Transit 不在 EPA/DOE 輕型車油耗目錄中；驗收預期是明確回報不可用，不得配成其他 Ford 車型或捏造 MPG。
- 年度銷售排名不等於資料庫支援正確。真正驗收需針對這 50 組逐一檢查候選、年份、動力、EPA ID 與 MPG/MPGe 單位。

## 建議的機器可讀 fixture 欄位

後續若把本表轉為自動測試，fixture 至少應包含：

```text
brand_rank, make, model_rank, query_aliases, canonical_nameplate,
model_years_to_sample, expected_fuel_types, must_not_match,
sales_source_url, source_tier
```

建議每個 nameplate 抽三個年份（最新、約五年前、約十年前）；50 個 nameplate 最少形成 150 個年份層級案例，再針對多動力與 AWD/2WD 車型展開 variant 測試。

## 即時驗證結果

以 `backend` 目錄執行：

```bash
uv run python ../scripts/smoke/check_popular_vehicle_catalog.py
```

結果為 60/60 符合預期：59 組解析到年份、品牌、EPA model、EPA vehicle ID、燃料種類與正值 combined MPG；2025 Ford Transit 依預期回報目錄不可用。測試工具只為驗證而遍歷配置選項，產品 UI 仍會要求使用者確認車身、驅動、引擎或變速箱，不會把驗證工具挑到的代表配置當成使用者的車。

這輪發現並修復：

- 前綴誤配會把 Corolla Cross、Bronco Sport、Wagoneer S 混進不同 nameplate。
- EV／PHEV／FCEV 候選可能進入液體燃料流程，最後才丟出 provider error；現在已先排除可辨識標籤，剩餘不支援記錄會回傳清楚的 `no_match`。
- 市場系列名稱 `F-Series`、BMW `3 Series`／`4 Series`、Mercedes-Benz `G-Class` 與 EPA model 命名不同；現在只展開成受限的系列候選，仍保留配置確認。

### PostgreSQL 公共車輛快取

正式環境沿用既有 PostgreSQL 的 `gaswise` schema，新增獨立 `vehicle_records` 表。它只保存公開 EPA vehicle ID 與已驗證的車輛 payload、來源、抓取時間及 30 天更新期限，不保存哪位使用者選了哪台車。服務流程是記憶體快取 → PostgreSQL 新鮮記錄 → EPA/DOE 回源；DB cache miss、過期或暫時故障時仍以 EPA 為權威來源。部署啟動後會在背景暖入本驗證集的 59 筆可支援代表配置，Ford Transit 不建立假記錄。

本機不保存 production DSN；需要驗證同一批公共資料時，使用管理 SSH 金鑰建立只綁 `127.0.0.1` 的臨時 tunnel，將 server 私有 `.env` 的 DSN 只注入該次程序，完成後立即關閉。2026-10-22 已用此方式確認 59 筆記錄、12 個品牌皆為 2025 且仍在更新期限內，過程未公開 PostgreSQL port 或輸出密碼。
