# AU_REE

澳洲稀土研究資料管線，現有試點為 WA 與 SA。文件、資源量及空間證據經核可後再發布到 GeoPackage。NetworkX 只用於重建圖譜與查詢。

[研究規格](PLAN.md) · [開發規則](AGENTS.md) · [研究驗收紀錄](docs/validation.md)

## 快速開始

使用 Python 3.11 或 3.12、uv 及支援檔案鎖與硬連結的 POSIX 環境。第一次安裝需可取得已鎖定的依賴，後續測試與重播均可離線執行。

```bash
uv sync --locked --python 3.12
./au-ree --help
uv run --offline --frozen pytest -q
PYTHONPATH=src uv run --offline --frozen python -m au_ree.benchmark
```

從最新 main 建立以功能命名的 GitHub 分支，於分支上測試。根目錄只保留三份導覽與規範文件。新增研究證據時更新既有驗收章節。

## 架構

| 位置 | 職責 |
|---|---|
| src/domain、src/schemas | 單位以外的純驗算、表頭、礦權編號與本體契約 |
| src/ingestion、src/extraction、src/validation | 文件註冊、版面、OCR、候選抽取、單位與選版 |
| src/contracts | 交換用 Snapshot、空間涵蓋證明和關聯資料結構 |
| src/gis、src/resolution | 州別資料來源、礦權配對及空間量測 |
| src/storage | 核可紀錄、資料庫遷移、交易發布與稽核 |
| src/graph、src/au_ree | 可重建圖譜、跨模組查詢與統一命令列 |

純領域規則供多個模組共用。原有 storage.snapshot、validation.checks 匯入路徑仍可使用。套件依賴方向與文件路徑由回歸測試檢查。

擴充新州前先擴充州別契約、圖層型別及實體範圍測試，再於 gis.providers 註冊 TitleProvider。未知州別會被拒絕。Repository.query_projects 接受 states 集合，預設仍是 WA。尚未啟用跨州資源拆分、全澳資料抓取或 MCDA 排名。

## 私有資料操作

- `./au-ree ingest --help`、`./au-ree parse --help`、`./au-ree extract --help`、`./au-ree gis sync --help` 提供單階段入口。存取真實資料前核實授權。本機解析需要已校驗的 Docling、PaddleOCR 資產與可用的 Python 後端。使用獨立解析環境時，可在該環境執行 `PYTHONPATH=src python -m au_ree.cli parse --help`。
- `./au-ree pipeline run --offline --recipe data/recipe.json --directory data/dropzone --run data/layout --output data/candidate.json` 每次處理一份文件的一個估計情境，重用具來源雜湊的版面與 OCR，僅用本機 mock。需要時以 `--fixtures` 指定符合該表格的抽取回放，或用 `--assets` 指定解析資產。無對應素材時停止。執行紀錄在私有 review 目錄，候選變動時須使用新的輸出路徑。
- [Recipe](src/au_ree/pipeline.py) 包含 entry（LocalEntry）、base（既有快照與已確認的專案、礦床和關係）、jobs（同一已註冊發布事件的 Job 清單）及 coverage（互斥資源範圍識別碼）。[整合測試](tests/test_publication_workflow.py) 示範從合成 PDF 到正式發布的可重播流程。測試用 mock 不適合作為真實抽取精確率。
- [歷史資料準備工具](tests/evaluation/prepare_historical_estimate.py) 限開發集已標註、未列統一邊界品位的全案礦床彙總表。執行前核實估計基準日、原表、授權及使用範圍。工具只產生候選，不核可。
- 預設根目錄為 data。私有 PDF、快照、核可紀錄、審查輸出均不得提交。核可人名稱是本機審查紀錄，不具外部身分認證功能。請限制此目錄的寫入權，備份時連同註冊庫、來源與覆核紀錄一起備份。

### 驗證與人工決定

```bash
./au-ree validate --candidate data/candidate.json
./au-ree review --candidate data/candidate.json
```

人工比對原表、標頭、證據與範圍後才能執行 approve 或 reject。指定審查時看到的完整候選雜湊，以及核可的估計 UUID。省略估計 UUID 會涵蓋候選的全部估計。任何人都不得以自動通過取代人工決定。

```bash
./au-ree approve --candidate data/candidate.json --expected-hash "$HASH" \
  --estimate-id "$ESTIMATE_ID" --reviewer "$REVIEWER" --reason "$REASON"
./au-ree publish --candidate data/candidate.json
./au-ree audit
./au-ree graph rebuild
```

即使直接交付 APPROVED 狀態也必須符合本機最新核可紀錄。每筆決定綁定估計、欄位證據、發布、適用範圍、缺值及規則版本。修正需重新審查。已發布資料保留歷史，後續撤回須另建版本。historical_only 僅供追溯，禁止評分。

### 既有庫與 GIS 限制

`./au-ree migrate` 以候選檔將初版資料庫遷移至應用結構版本 2。驗證回讀、證據和圖譜後原子替換，舊檔保存在 database/snapshots。再次執行不修改已遷移的庫。未知版本拒絕遷移。舊資源量若缺核可須先補審，禁止自行補造決定。

控制視窗的觀測距離僅留在 infrastructure_distances，正式 project_features 的對應欄位為空。其他來源須經專案、設施種類、起點、時間和來源內容綁定的人工涵蓋確認。快照變更需重驗。距離無法證明運能、供電或水權。
