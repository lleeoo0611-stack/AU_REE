# AU_REE v3.1｜Week 3 空間來源與礦權配對

2026-12-16 於 Australia/Perth 日期範圍內擷取。程式與開發樣本驗收完成。**17 案中有 3 案取得具頁碼的礦權表**。只核對已揭露的專案與礦權識別關係，未認定持有比例、權利延續、可採範圍或完整礦區位置。

## 配對結果

[開發案例](tests/fixtures/gis/schedules.json) 取自 [AR3 2026 年報](https://ar3.com.au/annual-reports) PDF 第 33 頁，以及 [HAS 2026 年報](https://hastingstechmetals.com/reports) 第 99–101 頁。頁碼從 1 起算，礦權表基準日為 2026-06-30。原檔雜湊與公告日期見 [Week 2 分割](tests/fixtures/golden/split.json)。排除 VIC 與非目標專案。同一專案可有多個礦權，代碼改變時沿用專案 UUID。

|專案|州別|年報列數|政府編號命中|自動配對|待覆核|
|---|---|---:|---:|---:|---:|
|Koppamurra|SA|6|6|6|0|
|Yangibana|WA|70|70|67|3|
|Brockman|WA|7|7|4|3|
|合計| |83|83|77|6|

- 自動配對率 77/83（92.77%），未決率及送覆核率各 6/83（7.23%）。人工裁決 0/6。未決 6 筆都沒有綁定 ID。
- Yangibana 的 E09/2084、E09/2086、E09/2095 回傳 LIVE，但前兩筆 enddate 為 2026-10-30，第三筆為 2026-11-17。標記 OUTSIDE_PERIOD，保留原狀態，不推論已失效或續期。
- Brockman 的 E80/5248、E80/5977、E80/5978 仍為 PENDING，標記 NOT_GRANTED。西澳 2999-12-31 的開放期限保留原檔，在領域欄位轉為 null。
- 南澳 6 筆 WFS 起日比年報的授予日期早一天。保留來源日期，不自行校正。兩組日期均早於表列基準日，差異不影響本輪編號比對。涉及授予日當天的查詢須另查原始登記。
- 清冊涵蓋 3/17（17.65%），其餘 14 案標記 SOURCE_UNAVAILABLE / NO_SCHEDULE。沒有查閱獨立保留報告來調整門檻。缺資料不表示沒有礦權。

## 驗收範圍

|ID|本次證據|結論|
|---|---|---|
|T02、T03|更換發行人代碼保持 UUID，一案三張有效礦權，另測多案共用、別名、日期與位置衝突|通過|
|KPI-09|開發樣本未發現錯誤自動綁定，6 個未決案例均未綁定|開發集 0 件|
|KPI-10|已自動配對列對回 PDF 專案名稱、州別、編號、狀態，再對原始政府資料及版本|開發集 77/77，無獨立人工確認分母|
|KPI-11|待覆核 6/6 具原因及佇列證據，缺清冊表的 14 案另計|通過本次檢查|
|KPI-12|8/8 份快照具 SHA-256、擷取時間、來源 CRS，257/257 筆正規化資料連結版本|通過本次檢查|

[原檔交叉核對](tests/evaluation/verify_gis.py) 以另一段程式比對相同發行人及政府來源。核對的是已整理的礦權清單，未測量從任意 PDF 自動抽取的召回率。KPI-09、10 尚未經獨立人工複標與保留集驗收。全案不得據此宣稱正式 100% 正確。

## 圖層與控制點

[來源契約](config/data_sources.yaml) 記載服務 URL、來源目錄、涵蓋、授權及版本資訊。[試點設定](config/gis.yaml) 限定 Geraldton 及 Port Adelaide 測試窗。[本次重播摘要](tests/evaluation/week3_run.json) 保存快照指紋、筆數、原始 CRS 及 UTC 取得時間。下表資料均依 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 使用，程式進行區域篩選、欄位映射及投影轉換。

|來源與提供者|原始 EPSG|WA|SA|
|---|---:|---:|---:|
|[Data WA / DMPE 礦權 DMIRS-003](https://catalogue.data.wa.gov.au/dataset/mining-tenements-dmirs-003)|7844|77|—|
|[SA DEM / SARIG 礦產與蛋白石探勘許可](https://data.sa.gov.au/data/dataset/mineral-exploration-production-tenements)|7844|—|6|
|[Geoscience Australia 主要出口港](https://www.arcgis.com/home/item.html?id=8de4fa3964d2442d98d222f9e8c1ca1c)|3857|1|1|
|[Geoscience Australia 鐵路](https://www.arcgis.com/home/item.html?id=9dd0b398e56d4306b03b89050433febf)|3857|8|131|
|[Geoscience Australia 66 kV 以上輸電線](https://www.arcgis.com/home/item.html?id=70f23e91102a4d6899a776d093fa08ef)|7844|6|27|

WA 依 extract_da、SA 依 WFS 回應時間保留來源資訊。未提供圖層生效日的服務不得以下載日期代填。基設目錄更新年代不同，並非同日營運證明。礦權查詢限指定號碼，支援 WA 的 E、G、L、M、P 及 SA 的 EL。每州每次最多 100 筆編號，過大、空白、截斷、缺 CRS 或來源與範圍不一致的批次會中止。請縮小區域後另建快照。當前服務無法回推歷史，重播只接受取得日。

INV-09 以經緯順序儲存 EPSG:7844，EPSG:9473 計算單一礦權面積，GRS80 測地線檢查點距。使用獨立的 Web Mercator 公式與 MGA 50、54 分帶中央經線測試。兩個港口轉換結果與同圖層經緯欄位差距均小於 0.001 m，通過 2 m 開發檢查。這僅反映欄位一致性，不能推論實際測量精度。行政區使用粗略範圍檢查，專案幾何存在時附加相交檢查。開發清冊尚無獨立專案界線。模糊名稱相似度 0.8 僅產生候選。全域最近設施、線段內最近點、礦權聯集及正式 GeoPackage 留待 Week 6。不得將本次局部樣本直接用於排名。

## 操作與重播

在 repo 根目錄執行。安裝階段使用 `uv sync --locked --python 3.12 --extra gis --extra sources`。預設 dev 也包含離線測試所需的 Shapely、pyproj、型別套件及 httpx。投影使用 Shapely 2.1 以上與 pyproj，無需啟動桌面 GIS。

```bash
uv lock --offline --check
uv run --offline --frozen ruff format --check .
uv run --offline --frozen ruff check .
uv run --offline --frozen mypy src
uv run --offline --frozen pytest -q
PYTHONPATH=src uv run --offline --frozen python -m schemas.export
git diff --exit-code -- schemas
```

Python 3.11.18、3.12.14 分別執行 282 項測試。pytest-socket 禁網，使用合成幾何及 MockTransport。以下取樣與核對流程獨立於 pytest。確認來源許可及授權後才執行第一行，每次連線需選新目錄。第二行完全離線，不會在快照遺失時自動連線。

```bash
PYTHONPATH=src uv run --frozen python -m gis.pilot --root data/w3 --live
PYTHONPATH=src uv run --offline --frozen python -m gis.pilot --root data/w3
```

私有根目錄包含 raw/gis 下的原始 GeoJSON、snapshots/gis.json、parsed/gis 下的 tenements.json、infrastructure.json、report.json，以及 review/review_queue.json。收件與覆核採單寫入者批次，重播保留歷史裁決。不同快照使用獨立根目錄。公開 repo 僅保存合成幾何、來源索引、少量識別事實與驗證摘要。

使用 Week 2 私有年報、逐文件授權與 Poppler 執行以下核對。文件 key 為 7752458、7763164。原檔可能出現交叉參照表起始索引警告，本次 83 列均可唯一定位。只有相同原始快照應產生相同摘要，新抓資料要重新查核。

```bash
PYTHONPATH=src uv run --offline --frozen python tests/evaluation/verify_gis.py \
  data/dropzone --root data/w3 --rights data/gold-rights.json
```
