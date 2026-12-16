# Week 6｜GeoPackage 正式庫、空間圖譜與驗收

本週依 [PLAN.md](PLAN.md) §5、§7 實作。正式庫是私有的 `data/database/ree_master.gpkg`。公開版本包含程式、合成測試及重播方法。請勿提交正式庫、PDF、權限、覆核佇列或本機快照。

## 發布與回復

- `storage.snapshot.Snapshot` 接受完整快照，包含有時區的截止時間、來源版本、Week 2 Receipt、Week 3 實體及連結、Week 5 Version、Evidence、缺值原因與選用疊圖。提交新版本時帶齊舊發布、估計及證據。以新 UUID 和 supersedes_id 修訂估計。GIS 試點命令只適合建立或重播 GIS 版，不能用來清空已有資源的正式庫。
- `Repository(root).publish(snapshot)` 是唯一正式入口，也可傳入 JSON 字串或位元組。root 預設為 data，與 Registry 共用。先重驗模型、來源權限、註冊回條、PDF 位元組與頁數，再核對每個已揭露數值的文件、頁碼、格位或座標框、原值、單位與換算結果。可識別的同表列標籤必須一致。未報含量須顯式提供 NOT_REPORTED。這些驗證無法取代對 PDF 版面的人工核可。
- 只接收 APPROVED 的估計與資源。抽取或黃金集的 PENDING、VALIDATED 均不會自動升格。失敗批次送入 `review/review_queue.json`，以候選摘要與錯誤追蹤，修正後整批重新驗證。無法解析出文件時使用由批次雜湊生成的覆核識別碼。
- POSIX 單寫入鎖、逐連線外鍵、同檔案系統建立候選包與 SQLite 交易。寫入九類實體、關係、發布事件、版本期間、缺值原因、空間特徵與快照。Decimal 儲存為十進位文字，幾何儲存為 GDA2020 GeoPackage binary。先查外鍵、完整性、摘要與回讀一致性，再重建圖、核對端點與查詢。通過後保留舊版於 `database/snapshots/<UUID>.gpkg`，用原子替換更新正式路徑。相同快照重播沿用原檔。請勿直接從 QGIS 編輯或長時間持有寫入連線。
- `Repository.load(snapshot_id)` 讀取指定版本。`rebuild(as_of)` 選取截止時已存在的最新完整資料快照，禁止使用未來空間圖層。沒有當時快照會報錯。圖譜只在記憶體重建，無第二套持久化圖資料。NetworkXStore 提供 get_node、neighbors、get_subgraph、query_projects。

## 操作

在已備妥 uv 預設 dev 群組的 repo 根目錄執行。以下第一條命令需要 [Week 3](WEEK3.md) 私有 GIS 原檔和 manifest，會離線重算該目錄的解析產物與配對紀錄。PyQGIS 需另備系統環境。

```bash
PYTHONPATH=src uv run --offline --frozen python -m storage.pilot --gis-root data/w3
QT_QPA_PLATFORM=offscreen /usr/bin/python3 tests/evaluation/verify_qgis.py data/database/ree_master.gpkg
PYTHONPATH=src uv run --offline --frozen python tests/evaluation/verify_week6.py \
  --mode live --directory data/dropzone --rights data/rights.json
```

最後一條命令僅使用授權的本機開發集，按 Week 2 公告 key 命名 PDF，rights.json 為 key 至 Rights 的對照表。在暫存目錄驗證人工標註、實際來源與拒收結果，結束後清除。不修改正式庫，未使用保留集。

以下示範查詢需設定 PYTHONPATH=src。U、Th 門檻為範例，由呼叫者指定，分別使用噸位加權平均濃度。未設定法定或投資判斷標準。

```python
from datetime import datetime
from decimal import Decimal
from storage.repository import Repository

repo = Repository()
hits = repo.query_projects(
    as_of=datetime.fromisoformat("2026-12-16T23:59:59.999999+08:00"),
    u_limit=Decimal("10"), th_limit=Decimal("20"),
)
print(repo.audit(), hits)
```

WA 專案按 INV-05～08 選定不重疊的主情境資源，排除替代情境、儲量、小計、總計。僅保留同基準、完整涵蓋且 Σ(T × MREO) ÷ Σ(T × TREO) > 0.25、距港口 ≤ 200 km、U 與 Th 分別嚴格低於門檻者。任一必要濃度缺值即不入選。結果帶快照和資源 UUID，可沿 SUPPORTED_BY、LOCATED_IN 追溯。

## 實測範圍

|項目|結果|
|---|---|
|KPI-06 正式列證據覆蓋率|合成正式庫歷史案例 3/3（100%）。實際試點核可資源量 0 筆，分母為零，coverage 為 null，研究 KPI 待核可後再測|
|KPI-07 已知失敗誤入庫|23 類合成異常均未改動正式檔。5 份真實開發報告共 24 筆 PENDING，隔離重播誤入庫 0/24。未測全部歷史失敗母體|
|T11～T15|缺證據、錯誤來源、單位與驗算失敗會拒收。80 → 100 Mt，替代 60 Mt 不影響主情境，儲量 40 Mt 拒收。90 與 10 Mt 案例為 24%|
|T16～T18、T23|重疊聯集 70%，缺 U／Th 不通過，25% 排除、25.01% 可入選，200 km 包含、200.01 km 排除。中斷圖重建保留舊庫|
|離線 GIS 重播|2026-12-16 澳洲西部時間，WA 13、SA 4 個專案，83 礦權、174 設施，77 條配對、9 條距離，NetworkX 274 節點、86 邊。兩次重播正式檔 SHA-256 相同|
|QGIS 3.40.6|四個圖層均可讀且為 EPSG:7844。83 筆礦權與 174 筆設施的幾何有效。17 筆專案沒有獨立座標，礦床圖層為空|

`audit(known_failures=frozenset(...))` 以失敗資源 UUID 集合與正式列求交集。沒有提供失敗樣本時不報零。證據覆蓋率依不同 resource_id 計算，先回查註冊檔、連結與數值，完整性破壞直接報錯。

空間距離優先從礦床位置起算，缺位置改用已配對的有效礦權邊界。用局部等距投影與加密線段近似找最近點，再以 GRS80 測地量距。面積逐筆轉 EPSG:9473 再聯集。Native Title 申請、裁定、協議分欄。只有 3 個專案可計算港口、鐵路、電網距離，另 14 個保留缺值。結果只代表 Week 3 擷取範圍內最近設施，無法推論運能、用水權或採礦許可。水源、保護區和 Native Title 的真實圖資尚未匯入。

## 離線品質檢查

Python 3.11、3.12 各 416 項通過，含 Week 6 新增 47 項。INV-01～11 沿用既有契約及本週入庫檢核。pytest 禁用 socket，無外部模型、GIS 或下載。

```bash
uv lock --offline --check
PYTHONPATH=src uv run --offline --frozen python -m schemas.export
git diff --exit-code -- schemas
uv run --offline --frozen ruff format --check .
uv run --offline --frozen ruff check .
uv run --offline --frozen mypy src
uv run --offline --frozen pytest -q
```
