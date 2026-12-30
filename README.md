# AU_REE

澳洲稀土研究資料管線，現有試點為 WA 與 SA。文件、資源量及空間證據經自動交叉驗證後發布到 GeoPackage。NetworkX 只用於重建圖譜與查詢。

[研究規格](PLAN.md) · [開發規則](AGENTS.md) · [研究驗收紀錄](docs/validation.md)

[WA／SA 試點證據清冊](config/pilot_evidence.json)涵蓋 17 案。請搭配[逐案空間觀測](tests/evaluation/pilot_observations.json)與[真實模型實測](tests/evaluation/pilot_metrics.json)使用。研究用結果與正式 GeoPackage 分開，資料限制與重播命令收錄於[研究驗收紀錄](docs/validation.md)。

[JORC 全文抽取診斷](tests/evaluation/jorc_metrics.json)另列 10 個資源量任務與 4 份跨年回歸的欄位評分。[跨專案留出評測](tests/evaluation/holdout_metrics.json)另列凍結結果與事後探索。評測工具不具寫入權限。正式批次在 Docling／OCR 版面之外，另以原生全文核對來源。

[跨專案表格評測](tests/evaluation/generalization_metrics.json)在獨立的 WA／SA 樣本命中 1／5 列。修正分段表頭與數字註腳後，[13 份文件的回歸結果](tests/evaluation/table_regression_metrics.json)為 182／182 列。新樣本已轉為開發資料，尚待其他專案獨立驗證。

[最新分組評測](tests/evaluation/grouped_metrics.json)的六份新文件只有一份含正例。首次獨立測試漏掉 3／3 列。修正多層原礦品位後，[事後回歸](tests/evaluation/grouped_regression.json)命中 3／3 列。尚無足夠獨立樣本估計全澳準確率。

[讀取器實測](docs/validation.md#讀取器實測)用 19 份曾用於開發的報告重播 185 列。純文字完整命中 46 列，加入 Docling 後命中 185 列，再加入 PaddleOCR 沒有增加命中。當中 93 列取得 B 級，另外 92 列為 C 級。這批資料用於比較讀取方式，仍需獨立掃描件驗證 OCR 的效益。

[跨州缺口表](tests/evaluation/cross_state_gaps.csv)列出 59 個候選項目，含 50 個專案。其中 37 個專案有文件關聯，29 個有可計算距離的空間觀測。[逐列評測](docs/validation.md#全澳文件的專案涵蓋率)在 39 個可研究專案中找到 4 個具 A 或 B 級明細的專案，只有 10 份文件納入版面快取。文件、幾何與資源量驗證分開統計。詳見[判讀與限制](docs/validation.md)。

## 快速開始

使用 Python 3.12.x、uv 及支援檔案鎖與硬連結的 POSIX 環境。原本使用 3.11 的環境請以 3.12 重新同步。第一次安裝需可取得已鎖定的依賴，後續測試與重播均可離線執行。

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
| src/storage | 驗證紀錄、資料庫遷移、交易發布與稽核 |
| src/graph、src/au_ree | 可重建圖譜、跨模組查詢與統一命令列 |

純領域規則供多個模組共用。原有 storage.snapshot、validation.checks 匯入路徑仍可使用。套件依賴方向與文件路徑由回歸測試檢查。

擴充新州前先擴充州別契約、圖層型別及實體範圍測試，再於 gis.providers 註冊 TitleProvider。未知州別會被拒絕。Repository.query_projects 接受 states 集合，預設仍是 WA。尚未啟用跨州資源拆分、全澳資料抓取或 MCDA 排名。

### 跨專案欄位驗證

對已授權的本機文件，`semantic --fields` 預設執行以下流程。

1. 先把 Docling 版面和可用的 OCR 整理成結構化文本。保留頁碼、表題、註腳、跨頁表頭來源、儲存格合併範圍、空格及原始字串。
2. LLM 先讀文件段落，再逐表讀取完整表格。文件段落只提供上下文。模型從本表的證據 ID、欄位角色與逐列分類中選擇，禁止回傳數字或改寫原文。
3. Python 按列與欄回讀原格，核對原生文字、單位、分類、歸屬及基準。最後執行舊規則作對照。命令只輸出統計、失敗原因、指紋與模型識別，不寫入研究或正式資料庫。

預設報表 `field-audit/3` 的 `row_decisions` 統計模型選擇，`clear_detail_pairs` 僅計入同列礦量與總品位均有證據、且列檢查無衝突的配對。未開啟驗算時，這項指標無法證明質量守恆。重播舊版兩階段輸出須明示 `--fields --legacy-fields`，新版不會自動改用舊結果。

```bash
./au-ree semantic --root "$ROOT" --run "$RUN" --occurrence-id "$OCCURRENCE" \
  --fields --all-tables --mode mock --fixtures "$FIXTURES"
./au-ree semantic --root "$ROOT" --run "$RUN" --occurrence-id "$OCCURRENCE" \
  --fields --all-tables --mode local --weights "$WEIGHTS"
```

表格優先實驗使用同一份授權版面。C 組只給模型表題、表頭，再另送列標籤與是否有數值的標記。D 組先走相同流程，證據不足時才補讀同表相關小節、段落與註腳。兩組沿用原格回讀與獨立驗證規則，不做含量運算或發布。這兩個選項不改變預設讀取器。

```bash
for arm in C D
do
  ./au-ree semantic --root "$ROOT" --run "$RUN" --occurrence-id "$OCCURRENCE" \
    --fields --table-first "$arm" --source-id "$SOURCE_ID" --mode mock --fixtures "$FIXTURES"
done
```

每一階段都用獨立指紋從 `$FIXTURES/fields/<request_id>.json` 讀取回覆。已授權的本機實測將 `--mode mock --fixtures "$FIXTURES"` 改成 `--mode local --weights "$WEIGHTS"`，使用經雜湊驗證的 Ministral 3 8B。實驗不接受 `--check-mass`、`--compact`、`--legacy-fields` 或雲端模型。詳見[表格優先實驗](docs/validation.md#表格優先實驗)。

要在同一張表比較規則與簡版模型，並逐欄核對原文，使用下列指令。每張有資料的表只呼叫一次簡版模型，省略文件提示。離線測試改用 `--mode mock --fixtures "$FIXTURES"`，回放路徑為 `$FIXTURES/compact/<source_id>.json`。

```bash
./au-ree semantic --root "$ROOT" --run "$RUN" --occurrence-id "$OCCURRENCE" \
  --fields --compact --all-tables --mode local --weights "$WEIGHTS"
```

新舊報表均分列舊規則找到的格位對（`grid_pairs`）、同列礦量與總品位均通過欄位核對的格位對（`supported_pairs`），以及兩者相同的格位對（`shared_pairs`）。格位吻合不能證明整列或專案歸屬正確。

遇到角色重複或含量揭露矛盾，`conflicts` 列出衝突概念、表頭代號與原因。仍有可核對欄位時記 `PARTIAL`，沒有可核對欄位時記 `CONFLICT`。兩者皆禁止該列數學驗算及升至 L3。錯誤來源、未知 ID、重複鍵仍拒收。單獨使用 `--compact` 時保留嚴格模式。

省略表格選擇參數並使用預設 mock 模式可先列出 ID。單表審查用 `--source-id "$SOURCE_ID"` 取代 `--all-tables`。只有單表可另加 `--check-mass`，須具相應授權。模型推論也須另有授權。mock 依文件及表格請求指紋讀取 `$FIXTURES/fields/<request_id>.json`，缺少回放時停止。

本機推論可用 `uv sync --locked --extra local-llm` 備妥執行環境，部分平台需 C++ 編譯工具。權重需另備官方 Ministral 3 8B Instruct 2512 Q4_K_M。離線流程不會下載權重或呼叫外部模型。原有 `semantic --compact`、完整表格與逐列模式保留為比較基準。詳見[模型來源與分級限制](docs/validation.md)。

## 私有資料操作

- `./au-ree ingest --help`、`./au-ree parse --help`、`./au-ree extract --help`、`./au-ree gis sync --help` 提供單階段入口。存取真實資料前核實授權。本機解析需要已校驗的 Docling、PaddleOCR 資產與可用的 Python 後端。使用獨立解析環境時，可在該環境執行 `PYTHONPATH=src python -m au_ree.cli parse --help`。
- `./au-ree pipeline run --offline --recipe data/recipe.json --directory data/dropzone --run data/layout --output data/candidate.json` 每次處理一份文件的一個估計情境，重用具來源雜湊的版面與 OCR，僅用本機 mock。需要時以 `--fixtures` 指定符合該表格的抽取回放，或用 `--assets` 指定解析資產。無對應素材時停止。執行紀錄在私有 review 目錄，候選變動時須使用新的輸出路徑。
- [Recipe](src/au_ree/pipeline.py) 包含 entry（LocalEntry）、base（既有快照與已確認的專案、礦床和關係）、jobs（同一已註冊發布事件的 Job 清單）及 coverage（互斥資源範圍識別碼）。[整合測試](tests/test_publication_workflow.py) 示範從合成 PDF 到正式發布的可重播流程。測試用 mock 不適合作為真實抽取精確率。
- [歷史資料準備工具](tests/evaluation/prepare_historical_estimate.py) 限開發集已標註、未列統一邊界品位的全案礦床彙總表。執行前核實估計基準日、原表、授權及使用範圍。工具只產生候選，不核可。
- 預設根目錄為 data。私有 PDF、快照、驗證紀錄、審查輸出均不得提交。本機稽核紀錄不提供外部身分認證。請限制此目錄的寫入權，備份時連同註冊庫、來源與覆核紀錄一起備份。

### 全澳研究清冊與來源重播

[研究清冊](config/national_roster.json)分開記錄專案、礦床和勘探目標。八個州與領地都有來源狀態。`METADATA` 表示已取得目錄或資料摘要，`PORTAL` 表示查到入口，`NOT_VERIFIED` 表示尚未核實服務。正式 WA／SA 契約維持原範圍。專案 UUID 不隨公司改名，歷史持有人、收購及子公司關係限所引證據與觀測日。未知成因與開發階段保留 `UNKNOWN`。

[保留組](config/reserved_projects.json)先固定候選身分。清冊驗證會檢查別名、專案群組、已知發行人和關聯方是否跨組。公開地圖及索引可列出多個專案，後續評測還須對實際輸入的 PDF 雜湊、公司沿革與版型去重。不得用保留組調參或把這次搜尋當作模型盲測。

命令從 repo 根目錄執行。`R` 是私有研究區，`T` 是先前 coverage 作業的輸入。先將已核對的 coverage 登錄庫複製到 `$R/index`，含 intake.sqlite 與 raw/pdf。重播需要相同來源的本機檔案和權限。只有清冊查詢可在沒有私有資料時直接執行。

```bash
R=data/research/national
T=data/research/tables
./au-ree national roster
./au-ree national link --root "$R/index" --catalog "$T/pinned.json" \
  --report "$T/complete/report.json" --rights "$T/permissions.json" --output "$R/linked"
./au-ree national collect --root "$R/index" --directory "$R/index/raw/pdf" \
  --manifest tests/evaluation/national_sources.json --grants "$R/ann_grants.json" \
  --output "$R/documents"
./au-ree national sarig --cache "$R/sarig-cache" --layers data/research/layers \
  --output "$R/sarig"
./au-ree national gemis --cache "$R/gemis-cache" --index tests/evaluation/gemis_search.json \
  --project 094a6c5a-c4ac-5475-bf76-cc50605f8799 --term "Nolans Bore" --output "$R/gemis"
```

- `link` 共用原有 coverage 輸入、權限、收據、截止日及版本驗證，保存文件提及與逐頁引用候選。清冊中另有明確 PDF 引用時，必須同時符合原網址和 SHA-256 才補連。關聯及歷史存在研究登錄庫，正式發布另走原有驗證流程。
- `collect` 讀取[來源清單範例](tests/evaluation/national_sources.json)。每筆識別碼為 `provider/key`。私有授權檔是以該識別碼為鍵的 JSON 物件。每個值包含完全相同的 `url` 和既有 `rights` 欄位。取得和保存權都必須明確，未知權限、來源不符、超過截止日和保留組一律排除。只知道日期時用本地日零時編碼並註明 `date_precision=DAY`。只知道年份時保留目錄紀錄。
- 預設只讀 `<sha256>.pdf` 或已登錄的同雜湊檔案。另設 `--mode live` 才可從已授權的 URL 串流，拒絕重導、非 PDF、超過 100 MiB 和雜湊不符。每次實際請求後隨機暫停 2 至 5 秒。MarkitDigital 與 InvestorHub 依既有 Listing 核對，Local 限本機。CompanyWebsite、SARIG、WAMEX、GEMIS 和 StateGeological 可匯入指定檔案，WAMEX 及一般州政府入口仍需事先取得確切資源網址。變更內容或權利須附 `revision_of` 與 `revision_reason`。
- `sarig` 重播已固定的 CKAN 分頁與兩層 WFS，輸出逐筆 `links.json`、稽核表及符合條件的 `requests.json`。可將後者交給 `collect --manifest`，仍須獨立的授權檔。`gemis` 改用 `--mode live` 並省略 `--index` 才會向 NT 官方 DSpace 查詢。只接受未保留的北領地專案與清冊名稱或別名。回應可能含個資，目錄快取、PDF 與權限檔都不得上傳。
- 查閱 `results.json` 的逐筆結果及 `summary.json` 的本批狀態。未取得文件時仍會輸出缺口。`gaps.csv` 依每個來源最新版本計算每案不同 PDF 數、來源事件數、尚未連結的清冊 PDF 數和缺少的標題類型。L1 至 L6 依序表示資源量、研究報告、冶金、定期報告、勘探及簡報。無法分類用 UNKNOWN。缺口中的零只代表文件計數，不能當作品位、礦量或地理覆蓋值。

### 跨州研究重播

**開發期間僅用合成資料測試。** 本節真實資料操作需另有明確授權。Codex 審閱真實文件和圖層僅供系統開發評估對照，禁止記錄座標、入庫或擅自運算。詳見 [AGENTS.md](AGENTS.md)。下列 `cmp` 指令是原始基線 `f814acb` 的重播方式。表頭規則變更後，須分開保留不同版本的結果。

先複製上述研究登錄庫至獨立的私有工作目錄。另需系統提供的 Poppler（`pdftotext`），以原有 [WA／SA 與全澳基礎設施快照](tests/evaluation/pilot_layers.json)及[五州與領地的礦權查詢](config/regional_sources.json)重播。新圖層快取使用 SHA-256 作為檔名。每個快照保留原有時間與範圍。

- [發行人清單](tests/evaluation/issuer_releases.json)的公告索引放在 `index-pages/<index_sha256>`，授權 PDF 放在 `drop/<sha256>.pdf`。授權檔格式同 `collect`，鍵為 `CompanyWebsite/代碼/事件`、`InvestorHub/代碼/事件` 或 `Local/代碼/事件`。EXISTING 複用原始收據和權限。命令僅讀本機資料。
- `--observations` 選填。未核實發布日的舊報告只可支援清冊已引用的礦權觀測。例如 Dubbo 2024，將 PDF 放在權限檔同目錄，授權檔以雜湊為鍵，值含原 URL 與 rights。缺少時記 `MISSING_DOCUMENT`，不能借用其他年度的日期。

```bash
R=data/research/cross_state
uv sync --locked --no-dev --extra sources --extra gis
export PYTHONPATH=src
.venv/bin/python -m au_ree.cli national releases --root "$R/index" \
  --directory "$R/drop" --cache "$R/index-pages" --grants "$R/grants.json" --output "$R/documents"
.venv/bin/python -m au_ree.cli national spatial --audit --root "$R/index" \
  --layers data/research/layers --cache "$R/layers" --observations "$R/observed/rights.json" \
  --output "$R/spatial"
cmp "$R/spatial/cross_state_gaps.csv" tests/evaluation/cross_state_gaps.csv
cmp "$R/spatial/research_controls.json" tests/evaluation/research_controls.json
```

`national spatial` 預設離線。省略 `--audit` 可只重播 GIS，另以 `--mode live --cache "$R/new-layers" --output "$R/refresh"` 取得官方查詢的候選快照。服務範圍、物件 ID、版本和日期需重新核對，候選快照不會取代研究基線。其餘命令按原本環境需求安裝。

`regional_observations.json` 保留每筆礦權的判定與最近設施。距離為到圖層幾何的直線距離，無法表示運輸或併網可行性。`--audit` 逐頁篩選具授權及專案關聯的 PDF，私有 `document_signals.json` 記錄雜湊、頁碼及理由。公開 CSV 的零只代表該類訊號的計數。任何訊號都不能直接發布或排名。

### 逐列證據與套件評估

只有文件評測授權時，可單獨用 `national audit-tables`。先準備已停止更新的研究索引、Poppler 與本機 Docling 資產。此命令不啟動 GIS 或 LLM，不建立資料庫或版面快取，預設僅在標準輸出列出統計。新頁面的文字、格位與 OCR 結果只在記憶體處理。評測授權與本機文件使用權須另外確認。

```bash
PYTHONPATH=src python -m au_ree.cli national audit-tables \
  --mode live --local-rights-confirmed --index "$INDEX" --assets "$ASSETS"
```

- `--index` 指向已有 `intake.sqlite` 與 `raw/pdf/` 的目錄。若有交易附檔則停止。既有完整、已核對的版面快取可用 `--cache` 逐一路徑加入。遇到重複來源、缺少必要頁或摘要不符即停止。無快取的文件先讀全文，只把高價值頁送 Docling。
- 新讀取器也使用既有的 PDFium 檢查大幅點陣圖。縮圖在記憶體中判讀格線、欄間留白與頁面標題。選中不代表讀值成功。只有 Docling 與 OCR 對得上同一列、單位和欄位，且通過原有領域檢查，無文字行號的表格才有機會列入 A／B 級研究證據。正式發布仍須通過原本的獨立驗證。
- 選用 `--diagnostics "$R/audit.json"` 會在現有私有目錄新建一次性診斷檔。保留文件雜湊、專案 ID、處理階段、列級等級、頁碼、原因及證據與情境指紋，不保存原文、報表數值或座標。後續執行可加 `--compare-to "$R/audit.json" --diagnostics "$R/next.json"`。限相同清冊 ID、文件及專案連結、快取文件集合與 OCR 選項。`prior_run_change` 顯示新增、失去及保留 A／B 的專案數，個別 ID 僅保留在私有檔。使用者須另確認本機模型及快取內容一致。
- 預設僅統計新頁面的 OCR 需求，使用 `--ocr` 才呼叫本機 PaddleOCR，需在執行環境備妥相容後端。已提供的完整快取沿用既有 OCR 證據。`ocr_requests` 為依規則所需頁數，`ocr_processed` 包含快取重播。兩者不等時不可宣稱已完成 OCR。
- `baseline` 用既有快取加上其餘文件的原生文字，`combined` 以同版規則加入候選頁版面。`gained`、`lost` 以可研究的專案 ID 去重。`projects_ab` 是至少一列達 A 或 B 的專案聯集。詳見[選頁評測及限制](docs/validation.md#候選頁與跨專案驗證)。

#### 唯讀研究涵蓋率

已取得本機處理授權時，使用同一命令的 `--python-coverage` 模式。設定 `INDEX` 與 `ASSETS` 如上。需在含 Docling 和核心依賴的環境執行，`live` 僅表示讀取本機真實資料。

```bash
PYTHONPATH=src python -m au_ree.cli national audit-tables \
  --index "$INDEX" --assets "$ASSETS" --mode live --local-rights-confirmed \
  --python-coverage --runs 3
```

- 唯讀開啟已停止更新的索引快照，逐次驗證本機權限與 SHA-256。同一雜湊只解析一次，保留多個公告事件和專案連結。未連結文件不提供專案證據。每輪用 Poppler 自動選頁，先查已驗證的格網，再用本機 Docling 解析缺頁。未選到頁面的文件與零輸出專案均留在結果。
- `--runs` 預設為 1。多次執行會重讀 PDF、選頁及抽取，只共用同一程序的記憶體格網。可重複給 `--cache` 指向經授權的版面目錄。只接受具相符 `parser_profile` 的頁面，舊檔缺版本、設定或校驗失敗時重新解析。本模式沒有磁碟快取寫入器，不與 `--ocr`、`--diagnostics` 或 `--compare-to` 共用。
- 標準輸出是本機專用 JSON。先檢查 `signatures` 是否一致，再讀取 `timings`、`documents` 的失敗原因與證據指標、`projects` 的試點矩陣及其餘已關聯的 `other_projects`。單件失敗留在 `errors`，結果不一致時命令以非零狀態結束。多專案文件可出現在多列，總量應按文件雜湊去重。
- `direct` 需要同一明細的分類、礦量、TREO、單位、資源量語境及唯一專案。另看 `contextual`、`ambiguous`、`unqualified` 與 `unresolved`。獨立的 `complete_core` 還要求同一情境有礦床、估算基準日、截止品位及無衝突的研究版本。不能自行把不同文件的欄位聯集當成完整版本。沒有啟動含量驗算、模型、GIS、MCDA 或正式寫入。研究結果僅供追溯，詳見[驗收口徑](docs/validation.md#研究抽取與專案涵蓋率)。
- 研究估算採三個口徑。先看 `identified_estimates` 與 `identity_sources`，確認專案、礦床、有效日、資源範圍及測量基準所支持的身分。再看 `versions` 與 `version_sources`，只計入同一情境還有明確截止條件、且沒有數值衝突的研究版本。最後檢查 `publication_checked`，本模式固定為 `false`，不判定發布資格。
- 用 `memberships` 從來源範圍查回證據 ID。用 `relationships` 查看配對依據與判定，用 `reprint_links` 區分重刊和候選。缺截止條件仍可識別基礎身分，卻不能靠另一份文件補成完整情境。不同年份即使明細相同，也要核對估算基準日。跨版對照請用 `candidate_id` 與 `anchor_id`，語義指紋及以其分組的範圍 ID 會隨方法改變。

獲得獨立評測授權後，須切換到該次凍結的讀取器版本，才能用下列命令重播[澳洲稀土跨專案試驗](docs/validation.md#分析基準與澳洲跨專案試驗)。`PDF_DIR` 需含以文件 SHA-256 命名的本機 PDF，`ASSETS` 指向已備妥的模型。改用 `--opened-regression` 可用同版讀取器重播前次已開封組。兩組分開計分。只有行號與來源均可核對的列參與逐值評分，影像表的可見列數另列，精確率分母為零時輸出 `null`。

```bash
PYTHONPATH=src:tests python -m evaluation.vertify_reader_trial --australian \
  --mode live --local-rights-confirmed --directory "$PDF_DIR" --assets "$ASSETS" --ocr
```

新獨立組改用 `--design "$PRIVATE_TRIAL"` 取代 `--australian`，沿用澳洲評測格式。先固定選樣、讀取器及正解，保留外部稽核用的原始摘要。詳見[圖片與跨期表格驗證](docs/validation.md#圖片與跨期表格驗證)。不能用新程式重寫舊試驗的鎖定值。

全澳研究的 `national spatial --audit` 保留逐頁輸出，另產生 `row_evidence.json`。新報表不含原文、數值、幾何或座標。決定資料是否適合研究時要看各列的理由，頁面標籤只用來找線索。相同數值在不同列出現仍保留各自的來源識別碼，不代表有多筆獨立估計。

|欄位|用途|
|---|---|
|`documents[].rows`|依文件、頁碼、行號及候選識別碼，列出讀取方式、專案歸屬依據、驗算狀態、證據等級及問題|
|`documents[].tables`|有表頭依據的每張表分開統計 A～D 級，無法定位表格的文字線索保留在列清單|
|`documents[].pages`|保留同頁不同等級與拒讀原因。`MIXED` 表示同頁有不同結果或仍有結構問題|
|`levels`、`by_project`、`unassigned`|分開統計全部候選、已有歸屬線索及無法歸屬的候選。`PAGE_ONLY` 只屬弱線索|

預設使用兩種本機文字讀取方式。選填 `--audit-layout-cache` 時，另讀既有 Docling 及必要的 OCR 快取並核對來源。缺少指定快取會停止，不下載模型。逐列報表沒有正式發布或評分權限。

離線合成測試可用 `uv run --offline --frozen pytest -q tests/test_row_evidence.py tests/test_grouped_evaluation.py`。分組測試和閱讀器效益的判讀方式見[研究驗收紀錄](docs/validation.md)。

### 專案缺口、研究文件與公告引用

[17 案矩陣](tests/evaluation/coverage.csv)可搭配[文件來源](tests/evaluation/document_sources.csv)、[引用候選](tests/evaluation/citation_candidates.csv)、[待搜尋日期](tests/evaluation/reference_search.csv)及[評測紀錄](docs/validation.md)查閱。這個指令只更新研究用註冊表與線索，沒有寫入正式庫的介面。資料權限按發布事件管理，請使用獨立的私有目錄。

```bash
D=data/research/coverage
./au-ree coverage --root "$D/ledger" --directory "$D/drop" \
  --catalog "$D/catalog.json" --rights "$D/rights.json" \
  --as-of 2026-12-17 --limit 220 --depth 2 --poppler --output "$D/replay"
```

- 預設離線。僅在允許取得和保存原件時加上 `--live`。可先用既有 `python -m ingestion.markit` 或其 Scrapling 選項取得公告清單。CLI 接受 LISTED 或已含 SHA-256 的 DOWNLOADED 陣列。原清單應先處理失敗項目，不能靜默忽略。線上只連到由 documentKey 決定的 MarkitDigital 或指定的 InvestorHub 公開 PDF 網址。遇到拒絕或非預期回應，停止該公司的後續網路取件。依公司分開會話並隨機間隔 2–5 秒。
- 混合來源清單格式如下。範例為合成資料。每筆有時區的 date 是公告發表時間。InvestorHub 須另提供與數字 documentKey 一致的 `https://hermes-cdn.investorhub.com/announcement-pdfs/asx/<key>.pdf` 或 lse 路徑。Local 須有來源 url 與 sha256，只讀本機。無法確認公告時間的 Local 文件只填 observed_on，按研究觀測處理，不註冊成發布事件也不參與引用日期配對。既有檔案採 `<provider>/<symbol>/<documentKey>.pdf` 或附雜湊的平面檔名 `<documentKey>.pdf`。
- seed 預設 true。可把歷史清單中的備查文件設為 false，僅當有唯一引用候選時追蹤。先處理各公司的起始項目，然後逐層追蹤，depth 可設 0–3，limit 可設 1–1000，依來源事件去重。每個開放取件事件需獨立授權，既有註冊衝突須透過原有修訂程序處理。

```json
[
  {"symbol":"HAS","documentKey":"example","headline":"Annual Report","date":"2025-09-30T03:00:00Z","seed":true}
]
```

權限檔使用 `provider/symbol/documentKey` 作為鍵。以下範例預設不授權。

```json
{"MarkitDigital/HAS/example":{"basis":"Unconfirmed","license_status":"UNKNOWN","acquire":false,"retain":false}}
```

預設以 pypdf 讀取，重播本次結果須用 `--poppler` 及本機 pdftotext。輸出目錄必須尚未存在。report.json 保存來源、命中頁碼、個別缺口、查找方向及引用上下文雜湊。coverage.csv 逐案列出 25 欄。reference_search.csv 依發行人和引用日彙整未找到的公告。來源受限、拒收、超過配額等情況仍輸出結果並回傳 1。OCR_REQUIRED 只表示需要後續處理。相同事件的重播會驗證資料庫收據與 PDF 雜湊，不再向伺服器下載。

### 年度公告索引與多文件資源表

保留來源清單原件。Local 若屬倫敦發布，填入 `"exchange":"LSE"`。其餘預設採雪梨交易日。引用限同公司、未晚於來源的 ASX 公告。來源事件相同、已知同雜湊的轉載和倫敦公告都不當作 ASX 引用目標。相同日期多筆且無唯一相鄰標題時，保留歧義。公司代碼沿革須另有證據。

以下沿用前段 coverage 產出的檔案。若指令因個別來源受限而回傳 1，先讀取事件狀態。tables 只處理已註冊且仍符合授權的來源，會列出其他狀態的筆數。若無有效報告，請先排除輸入錯誤。

```bash
PYTHONPATH=src uv run --offline --frozen python -m ingestion.announcement_archive \
  "$D/replay/reference_search.csv" "$D/annual" "$D/announcement_matches.csv" --as-of 2026-12-17

./au-ree tables --root "$D/ledger" --report "$D/replay/report.json" \
  --catalog "$D/catalog.json" --rights "$D/rights.json" --output "$D/tables"
```

- 將合法保存的 ASX 年度清單放在 `$D/annual/<公司代碼><四位年份>.html`。按公告日輸出[年度索引對照](tests/evaluation/announcement_matches.csv)。缺清單與查無公告分開處理。年度清單的 idsId 僅用於查詢，不得充當 MarkitDigital 的 documentKey。新取得的來源須按原流程核實權限和識別碼，再重新執行 coverage。
- [表格命令](src/au_ree/tables.py)讀取相同目錄與授權檔，核對清單、收據、發布時間、文件雜湊和頁數。必須備有本機 pdftotext。以 `-layout` 版面搜尋噸位和 TREO，另用 pypdf 檢查原列文字。預設僅處理文字層，下節說明如何啟用混合解析。
- `resource_rows.json` 保存原欄位、單位、儲存格位置與拒收原因，限本機。異常留在私有帳本的 `review/review_queue.json`。公開的[逐文件](tests/evaluation/table_documents.csv)、[逐案](tests/evaluation/table_projects.csv)與[統計](tests/evaluation/table_metrics.json)只記錄衍生計數及版本。不同年度、重刊、分區、總計與小計都可各自出現，不能加總當作資源量。
- [跨專案測試](tests/evaluation/table_transfer_metrics.json)可透過 `pytest -q tests/test_table_transfer.py` 以指紋離線重算，不需原件。從頭重做版面解析、核對公告和執行本機模型則需要私有原件及授權。詳見[研究驗收紀錄](docs/validation.md)。

### 高召回率表格候選

`tables` 不帶版面選項時維持原來的文字讀取器。要加入 [Docling 與 PaddleOCR](src/extraction/document_layout.py)，先用已授權的 coverage 帳本，在私有目錄準備版面與 OCR 快取。下例以 Bash 執行，`DOC_PYTHON` 與 `OCR_PYTHON` 分別指向已安裝對應後端與核心依賴的 Python，`ASSETS` 指向符合 [SHA-256 清單](config/extraction_assets.json) 的本機權重。

```bash
inputs=(--root "$D/ledger" --report "$D/replay/report.json" --catalog "$D/catalog.json"
        --rights "$D/rights.json" --layout-cache "$D/page-cache")
PYTHONPATH=src "$DOC_PYTHON" -m au_ree.cli tables "${inputs[@]}" --prepare layout --layout-assets "$ASSETS"
PYTHONPATH=src "$OCR_PYTHON" -m au_ree.cli tables "${inputs[@]}" --prepare ocr --layout-assets "$ASSETS"
./au-ree tables "${inputs[@]}" --output "$D/hybrid"
```

若兩種引擎在同一環境，可直接在該環境用 `python -m au_ree.cli tables` 加上 `--layout-assets "$ASSETS"` 和 `--output` 一次完成。只給快取路徑時缺檔即停止。快取綁定 PDF 雜湊、頁碼和資產清單，OCR 另綁定版面摘要。更換權重、引擎或重試失敗頁時請使用新快取目錄。原始頁面、文字、模型輸出及工作目錄均限本機。

- [選頁](src/extraction/layout_quality.py)先掃描完整文字層，保留資源量訊號、相鄰頁、低文字量與亂碼頁。按頁執行 Docling，異常時以 PaddleOCR 讀取該頁，依不同表頭區域分組。保留每頁分流原因及 OCR 文字框數。即使版面評等良好，資源表缺欄、分類不明、註腳或單位無法判讀時，也會觸發一次 OCR。新規則可能需要額外頁面的文字框，舊快取須重新執行 `--prepare ocr`。
- [候選合併](src/extraction/table_regions.py)保留同頁多表、原始文字範圍、格位、標題與各來源讀值。依位置去重，跨頁引用同時保存表格與表頭所在頁碼。單一表格失敗不會移除同頁其他表格的候選。
- 私有 `layout_candidates.json` 按 PDF 雜湊保存研究候選、來源和異常。`line` 是從 1 起算的 Poppler 行號，無法唯一綁定時為 null。Docling 的 row、col 為頁內表格的零起算索引，OCR 的 col 為原始文字框索引。字元範圍採左閉右開。候選只用於評測，含衝突值及尚未確認資源分類、單位、情境的數值。此命令不產生正式估計、發布核可或排名。

### 判讀資源分類、單位與估計情境

使用上節的 `--layout-cache` 匯出混合解析結果時，會自動產生私有的 `semantic_rows.json`。也可以只用已註冊 PDF 的 Poppler 文字層執行下列命令。兩種來源互斥。省略兩個選項時沿用原有輸出。

```bash
./au-ree tables --root "$D/ledger" --report "$D/replay/report.json" \
  --catalog "$D/catalog.json" --rights "$D/rights.json" \
  --native-semantics --output "$D/text"
```

- 由文件 SHA-256 與 `candidate_index` 對應同一輸出目錄 `layout_candidates.json` 內的 `recovery.candidates`，索引自 0 起算。`candidate_id` 綁定該文件與候選證據。表頭來源頁、分類儲存格、原始標籤、期間與邊界品位文字保存在 `context`。OCR 單位證據的 `col` 為單位文字框索引，`row` 為所對應的數值文字框索引。
- [分類與情境](src/extraction/table_context.py)分開處理礦區、資源分類與彙總層級。明示分類、合併分類、小計和總計都可作為讀值。全寬分類標題僅對緊接的一列有效。其他空白分類須有明確分類與同名小計封閉的區間。兩種分類以加號並列時，除已定義的 M+I 外，須有明示總計或同一範圍內相鄰兩列的分類及噸位和支持小計。年代比較、同業比較、儲量、增減、勘探目標和替代情境分流。未明示主情境時不代選版本。
- [表頭判讀](src/extraction/table_grid.py)保留原始欄名、單位及註腳。單獨的 `Mt`、`kt` 或 `t` 必須有唯一分類欄及唯一 TREO 品位，且不得有其他可能的質量欄。若相同噸位與品位又在正文出現，只有順序與原文相符、至少三個數值且能唯一定位的表格列可消除歧義。
- [單位與證據](src/extraction/table_semantics.py)使用既有 INV-01 換算 Mt 及 ppm，保留原始位數與來源，Decimal 以字串輸出。`READING` 表示可用於研究比對，`EXCLUDED` 保留範圍外的列，`UNRESOLVED` 附歧義或驗證失敗原因。未解決的問題寫入私有異常佇列。所有狀態的 `publishable` 均為 false。
- `table_metrics.json` 的 `semantics` 區分 `TEXT_ONLY` 與 `HYBRID`。同一列可有多個異常。不可跨表、跨期間或把彙總與明細直接相加。詳見[研究驗收紀錄](docs/validation.md)與[回歸統計](tests/evaluation/semantic_metrics.json)。

### 含量與證據等級

`tables` 的兩種語義模式會產生私有 `disclosures.json`。使用文件雜湊、`candidate_id` 串回原值與證據。資源分類、噸位、品位、單位、可判讀的資源量情境及來源位置是本系統的研究讀值條件。JORC 尚有其他揭露責任，這套檢查不能認證整份報告符合 JORC。

|等級|條件與用途|
|---|---|
|A|可判讀的明細有獨立揭露的 contained TREO，質量驗算誤差 ≤ 2%，且無其他異常。仍須完整通過正式發布檢查。|
|B|可判讀明細在已辨認的表格欄位內未見 contained TREO。記 `NOT_REPORTED`，只供研究，不能外推到整份公告。|
|C|合併分類、彙總、證據不足、範圍不符或欄位未解，保留原因。缺格、未知單位、無完整欄位清單的漏讀均不能當成確認未報。|
|D|證據互斥、分母為零、驗算超差、子集大於總量或其他明確衝突。隔離原始證據。|

`reports` 保存各個原文含量、表頭和單位，`reported_kt` 保存可唯一換算的揭露值。`derived_kt` 是由 Mt × ppm ÷ 1000 獨立推算的數字，禁止回填揭露值。`mass_status`、`level` 及 `grid_status` 分別回答質量是否吻合、證據是否足夠，以及該列能否通過格位轉換。所有研究讀值均為 `publishable=false`。

[氧化物與測量基準](src/domain/basis.py)對 Ce、Y、Sc 保留納入、排除、未說明或衝突狀態，明確綁定數字和符號註腳。`oxide_cells` 保存可識別的分層氧化物欄位與分母。原礦品位、重礦物中的比例、占 TREO 的比例、精礦、可浸出與已回收數據不能混算。未限定的資源量 TREO 品位依原礦處理，未知或相互矛盾的限定條件則阻擋使用。領域規則由研究、模型欄位映射及正式核對共用，原生 PDF 讀取仍獨立執行。

### 比較版面與表格引擎

先備妥以 SHA-256 命名的授權 PDF、原始 Docling 版面快取與權重。舊的 `table-engines` 已分開。按用途選用 `uv sync --locked --extra documents`、`--extra pdf-tables` 或 `--extra table-magic`。最後一項另按平台準備 PaddlePaddle。除[原有模型](config/extraction_assets.json)外，PP-TableMagic 需按[表格模型清單](config/table_assets.json)準備每個版本的檔案，資料夾名用 `--` 取代模型 ID 的 `/`。後端會逐檔核對 SHA-256。可用不同的 Python 環境分別執行三次。

```bash
PYTHONPATH=src python -m au_ree.cli table-compare --mode live --local-rights-confirmed \
  --directory "$PDFS" --sha256 "$DIGEST" --pages 1 16 --layout-cache "$LAYOUT" \
  --cache "$VARIANTS" --engine PP_TABLEMAGIC --assets "$ASSETS" --output "$D/pp.json"
```

- 更換 `--engine` 為 `DOCLING_UNMATCHED` 可關閉格位配對，`PDFPLUMBER` 可讀向量表線。每次指定不同輸出檔。快取鍵綁定來源、頁、裁切框、版本、渲染器、比例與資產清單。解析模型或前處理改變時請改用新的快取目錄。
- 比較範圍由原有 Docling 表格定位決定。`matched` 只比原始噸位與品位數字對。缺格及無法解析均記錄漏讀，數字相同也須另外核對單位、分類和基準。無法唯一比對的候選僅作診斷，矛盾者隔離。替代引擎無正式寫入權。

### 從原頁影像核對數字

備妥前述混合解析快取、本機 Poppler `pdftoppm` 與 Tesseract 英文模型後，可在新的私有輸出目錄執行以下命令。

```bash
./au-ree tables "${inputs[@]}" --image-check --output "$D/image-check"
```

- [影像核對](src/extraction/image_evidence.py)只處理含 Paddle 數字證據的頁面。從同一原始 PDF 重新以 300 dpi 灰階渲染，交給 Tesseract 全頁辨識。二次辨識沒有提供任何預期答案。座標換回左上原點的 PDF 點，兩框中心須相互落在對方內部，交集須覆蓋小框至少 80%，雙向均只能配對一個字框。
- 私有 `image_evidence.json` 以文件 SHA-256、頁碼、`candidate_index`、`witness_index` 回連本次版面證據。保留原始字框、信心、引擎版本、影像及 TSV 雜湊。兩個欄位的文字須各自完全相符，包含小數位與千分符號，兩套引擎的信心均須至少 0.90，才記為 `LITERALS_MATCH`。信心是篩選閾值，未校準為正確率。
- 共享一格、位置歧義、讀值矛盾或低信心都進入異常佇列。即使數字相符，也保留原有 `UNANCHORED` 等問題。這一步無法證明表頭、單位、期間、礦床或含量，不能用影像框虛構文字行或放行入庫。缺少必要的本機工具時處理停止，不產出成功結果。

### 查閱主情境與歷史版本

`./au-ree versions --root data` 唯讀列出正式快照截止時間、版本、文件、範圍、情境、取代關係、`reprint_of` 及通過版本選取的 `included_rows`。仍須另行滿足指標完整性等評分規則。

- [選版](src/validation/selection.py)沿用發布時刻與生效日雙重限制。重刊須來自較晚的另一份文件，且礦床、不可分割範圍、基準日、主情境、邊界品位、所有核可列及其換算基準與已知噸位精度均相同。比對標準化數值，保留各自原始數字與證據。重刊連回唯一原版，不恢復已取代或撤回的估計。
- 有數值改動須有明確的 `supersedes_id`。局部修訂只可取代已獨立揭露的同一範圍，未修訂區保留原版本。舊總數不可自行按面積拆分。無法唯一選定主情境、分岔取代或範圍重疊時拒收。歷史限定版本保留證據並排除計分。

### 多公司與多文件批次

在同一個私有根目錄下使用已註冊的來源及可重播的 GIS 快照。初次執行需要一份共用的 Snapshot 目錄，含截止時間、公司、專案、礦床、有效的 owns 和 hosts、所引用的來源事件及證據。已有正式庫時可省略 base。提供同截止時間的 base 可以補入新公司、專案、礦床、關係和來源證據，識別碼衝突時停止。既有正式估計與 GIS 不從補充目錄覆寫。

[批次契約](src/au_ree/batch.py) 的 manifest.json 包含選填的 base 與非空 documents 陣列。下例為一筆文件。UUID、日期、權利與範圍必須來自資料目錄。若公司對應多個專案或礦床，需另外指定 project_id 和 deposit_id。系統不從公司名稱猜測所有權。

```json
{
  "entry": {
    "filename": "report.pdf",
    "publication": {
      "provider": "local",
      "event_key": "example-report",
      "title": "Example Resource",
      "published_at": "2025-05-01T07:00:00Z",
      "source_url": "https://example.org/report.pdf",
      "rights": {
        "basis": "synthetic local example",
        "license_status": "VERIFIED",
        "acquire": true,
        "retain": true,
        "external_llm_allowed": false
      }
    }
  },
  "company_id": "00000000-0000-4000-8000-000000000001",
  "effective_date": "2025-03-01",
  "resource_domain_id": "A",
  "scenario_id": "base",
  "is_primary_scenario": true,
  "oxide_basis": "TREO"
}
```

- entry 可附 sha256。資料有邊界品位時，提供 cutoff_value、cutoff_unit、cutoff_basis。MREO 需要 mreo_definition 和 same_sample_basis。版本替代以 supersedes_id 明訂，coverage 預設為單一 resource_domain_id。限定歷史研究者設定 historical_only。
- 系統先檢查權利與日期，核對公司到礦床的關係，再自動識別單一資源表群，依每頁格位產生 Recipe 和逐列 Job。live 允許跨頁面分列不同年度或邊界品位，須由原文唯一匹配基準日與主情境。只支援明示的 cut-off、% 或 ppm 和 TREO、TREO-CeO2 或 TREO+Y2O3。日期不唯一、同頁多情境、非主情境、掃描頁無原生文字或未解決的其他候選一律隔離。mock 維持單一表群回放，不能驗收發布。每批按清單順序處理，先列被取代的版本。
- 透過 `--gis-root` 和 `--schedules` 一起指定先前 gis sync 的快照及礦權清單。離線重播時按 UUID、州別、名稱及相同截止時間核對。GIS 隨成功發布的文件更新。未提供時沿用基礎快照。快照變更後不沿用距離涵蓋證明，局部觀測不作正式特徵。
- 缺少本機版面快取時傳入 `--assets` 指向已校驗的解析資產。執行環境須備妥對應 extras 和後端。離線回放使用 `--fixtures` 下的各 PDF SHA-256 子目錄，內含 route.json 及 extract.json。預設 mock 絕不發布。可參考[合成文件整合測試](tests/test_batch_pipeline.py)。

```bash
./au-ree batch --manifest data/manifest.json --directory data/dropzone \
  --run data/layout --output data/batches/replay --mode mock --fixtures data/replay
```

只有已確認文件允許外部處理時才執行下一條命令。live 使用 OpenAI Responses API，須安裝 llm extra 並在執行環境提供憑證。支援以 `--model` 指定可用的結構化輸出模型，以 `--escalation-model` 指定一次升級使用的其他模型。禁止把憑證放進清單。uv 的離線模式僅限制套件解析。

```bash
./au-ree batch --manifest data/manifest.json --directory data/dropzone \
  --run data/layout --output data/batches/live --mode live \
  --gis-root data/gis --schedules data/schedules.json
./au-ree audit
./au-ree graph rebuild
```

同一公告可在 `documents` 重複指定，每個 EstimateSet 一筆。系統共用註冊 PDF，分別核對其公司、專案、礦床、生效日、情境與原文頁面。這版支援不同礦床且證據頁互斥的估計。相同頁面、同礦床改標籤、範圍不明或格位未解都不會分拆發布。失敗列以 `row_failures` 逐列列出，禁止只取成功列組成正式版本。

### 自動發布與稽核

live 模式逐件自動驗證，在交易中寫入 GeoPackage。系統以已註冊的 PDF 原生文字獨立比對公司、專案、礦床、日期、資源量語意、表頭和整列數值，並從版面格位重算所有欄位、單位、質量守恆、證據與版本。只有結果一致才能發布。APPROVED 代表通過系統規則。[發布核對](src/extraction/publication_readings.py)另從已登錄的原件及綁定版面重新產生研究判讀，逐一對回 Job 的頁、表、列、分類、原始數字、單位及換算值。正式端使用 pypdf 原始行定位，研究匯出使用 Poppler 行號，兩者不可直接互換。禁止使用自行編輯的 semantic_rows.json 或 OCR 字面一致作為發布許可。新機器判定存於 review_decisions，識別為 system:pdf-layout-semantics，附選定讀值的 SHA-256。舊決定供歷史重播，不提供人工放行指令。

- 在呼叫模型前及正式發布時各從已註冊的 PDF 重建全文索引，核對分類列的逐字內容與出現次數。原生欄位解析器若能辨識該頁，也須與格位解析的欄位、單位和原值一致。未辨識出結構化候選時，仍要求逐列原文、表頭及全部發布規則通過。
- 同一基準日的修訂不可變更邊界品位，修訂基準日不可倒退。先解析完整版本鏈，再排除 historical_only，防止已被取代的舊值重新出現在查詢中。礦權有多個版本時，只排除起訖完整、與公告所報日期至查詢日完全不相交的版本，部分重疊或日期不明時保留衝突。
- 純掃描頁、無法對照原始文字、未報含量、來源衝突或不完整資料不自動發布。這種保守策略會犧牲召回率。驗證僅保證通過已列明的檢查，無法保證發行人原始揭露正確。
- 每個輸出目錄的 results.json 列出 PUBLISHED、VALIDATED、RESEARCH_ONLY、DUPLICATE 或 QUARANTINED，並在有結果時列出 Recipe 路徑與雜湊。native_pages、native_candidates 記錄掃描頁數與原生候選列數。graph_counts 記錄正式發布時重建的節點與邊數。失敗寫入 review/review_queue.json，批次繼續，結束時若有隔離則回傳 1。已發布的相同輸入重跑不呼叫模型。舊快照及 historical_only 限制保留。
- `validate` 與 `review` 只作檢視。若在產生候選後中斷，可執行 `./au-ree publish --candidate PATH --run data/layout`。會核對本機 live 執行紀錄與完整候選雜湊，重新通過同一套規則。資料均保留在存取受限的私有目錄。

- live 批次先把本機核對結果存成以內容雜湊命名的 `.disclosures.json`。符合範圍且只缺未揭露含量的版本以 `RESEARCH_ONLY` 結束，不送 LLM。資料衝突仍須隔離。送出任何外部模型請求前另查該文件處理權限。

### 南澳 SARIG 目錄

[目錄介面](src/ingestion/sarig.py)依[南澳地調局範例](https://github.com/GeologicalSurveySouthAustralia/SARIG-Catalogue-CSW)查詢公開 metadata。`--term` 指定網上搜尋詞，`--query` 只對已取得的標題與摘要進行本機篩選。每次最多取 50 筆。以輸出中的 `page.next_start` 作下一次 `--start`，值為 null 時已取完。重播、下一頁及查別的詞時請各用新檔名。

```bash
./au-ree gis sarig --mode live --term Koppamurra --directory "$D/sarig" --output "$D/hits.json"
./au-ree gis sarig --sha256 "$RESPONSE_DIGEST" --directory "$D/sarig" --output "$D/replay.json"
./au-ree gis sarig --import-file "$METADATA_XML" --directory "$D/sarig" --output "$D/iso.json"
```

省略 `--term` 的 live 模式查詢 Data.SA 的 SARIG 資料集，僅在機關、資料集、授權和服務網址完全符合設定時標出既有 SA 礦權 WFS。亦可離線讀取 ISO 19115 XML。搜尋回應可能含聯絡資料，只存於私有目錄。命中項目不自動下載附件、不推定 PDF 授權或礦權歸屬。

### 既有庫與 GIS 限制

`./au-ree migrate` 以候選檔將初版資料庫遷移至應用結構版本 2。驗證回讀、證據和圖譜後原子替換，舊檔保存在 database/snapshots。再次執行不修改已遷移的庫。未知版本拒絕遷移。舊資源量若缺歷史判定紀錄則停止遷移，禁止補造決定。

控制視窗的觀測距離僅留在 infrastructure_distances，正式 project_features 的對應欄位為空。其他來源須經專案、設施種類、起點、時間和來源內容綁定的有效涵蓋證明。快照變更需重驗。距離無法證明運能、供電或水權。
