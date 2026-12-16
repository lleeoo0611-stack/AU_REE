# AU_REE v3.1｜Week 5 結構化抽取、驗算與覆核

**2026-12-16 工程回歸通過，研究驗收部分完成。** 本週只產出具來源的候選、失敗歷史和當時可用的資源列選擇結果。沒有自動核可或寫入 GeoPackage。

## 交付範圍

|模組|行為|
|---|---|
|[模型介面](src/extraction/llm_provider.py)、[固定回放](src/extraction/mock_provider.py)|預設 mock。先查註冊發布事件及文件兩層權限。明確選擇 live 才能建立 SDK 客戶端，關閉 SDK 自動重試，要求嚴格 JSON Schema。模型只回傳頁面分類或候選原值。|
|[來源列](src/extraction/source_rows.py)、[映射](src/extraction/llm_mapper.py)|讀 Week 4 的原始表頭、列標籤、圖片框與註腳。逐欄比對原格、原值、原單位，按名稱解析 TREO 與扣鈰欄。比對獨立提供的專案、礦床、估計情境和邊界品位。產生 MineralResource 與 Evidence，狀態最高為 VALIDATED。|
|[流程](src/extraction/workflow.py)、[覆核紀錄](src/validation/review_queue.py)|依設定只讓可修正錯誤升級一次。首次失敗、升級預約及第二次回應分開保存，人工修正附理由和 UTC 時間。由來源 SHA-256、頁、表及列決定重試範圍。程序鎖、暫存檔、fsync、原子替換保障歷史。|
|[版本選取](src/validation/selection.py)|要求含時區的截止時間，檢查生效日與發布時刻，按礦床、範圍、主情境及明確取代關係重播。去除儲量、替代情境、總計、小計、未核可和重複列。衝突用 select_or_review 整批隔離。|
|[欄位評測](src/validation/field_scores.py)|以專案、文件版本、範圍、情境、頁表、分類、欄名、數值、單位做多重集合比對。錯配同時計 FP 和 FN，拒答保留分母，空分母為 null。|

### 重要界線

- INV-01～04、10、11 沿用 Week 1 Decimal 正規化、2% 含量守恆及本體模型。來源未揭露含量須由獨立資料確認，列入 `context.not_reported`，狀態保留 NOT_REPORTED。有原始數值時不能用缺值理由隱藏。MREO 需可比較的氧化物定義與相同取樣基準，MREO/TREO 比例欄不能當成 ppm，U3O8 不能當成 U。
- INV-05～08 只在同一估計、完整互斥分類都有核可列時對照總噸位。若有原報告精度，透過 `Version.tonnage_increments_mt` 逐列提供顯示增量，按半個增量計入容差。無已知增量的列不增加容差。由上游提供 `coverage` 的互斥區塊 ID，部分取代須先分成可獨立追蹤的小範圍。撤回以具時間的獨立事件指向原版，保留當時的歷史快照。未連結的競爭版本送審。已選資料可交給 `resource_metrics`，沿用含量加權與高可信度比例規則。
- 來源上下文、邊界品位、礦床與版本關係須有獨立來源。此版不自動認定未知範圍，也不會從頁面標題產生正式主情境。OCR 備援只處理單一明確分類欄、單位帶和格位關係的簡單表。跨欄歧義與損壞的表格需要重解析或覆核。
- 預設 `config/llm.yaml` 的升級模型為 null。無第二模型、相同模型、無證據、無授權或超過次數都不會升級。中斷後已預約的升級次數仍視為已消耗。覆核重匯只修改候選，不改原格，不會呼叫模型。覆核檔含原始回應，須限本機私有使用。檔案鎖使用 Linux 的 fcntl。

## 執行方式

從專案根目錄操作。輸入為 Week 2 Registry 所在目錄及 Week 4 含各 SHA-256 子目錄的執行資料夾。使用 `occurrence_id` 選定發布事件。權限不能從另一筆同檔事件繼承。

```bash
export PYTHONPATH="$PWD/src"
uv run --offline --frozen python -m extraction.run_week5 --help
uv run --offline --frozen python -m extraction.run_week5 \
  --registry data/intake --run data/week4/run-001 --route-document "$OCCURRENCE_ID" \
  --output data/week5/routes.json
uv run --offline --frozen python -m extraction.run_week5 \
  --registry data/intake --run data/week4/run-001 --job data/week5/job.json \
  --fixtures data/week5/mock-case --output data/week5/attempt-01.json
uv run --offline --frozen python -m extraction.run_week5 \
  --registry data/intake --run data/week4/run-001 --job data/week5/job.json \
  --correction data/week5/correction.json --output data/week5/review-01.json
```

- 每次使用新輸出檔。`--route-document` 做整份文件分類。低信心、未知分類或分類 JSON 格式異常保留頁面。單列命令獨立執行分流與驗算，先前已經覆核或保留重試紀錄時從歷史重新驗證。
- `Job` 使用 occurrence_id、page_number（從 1 起）、table_id（Docling 參照或 OCR）、row（從 0 起的當頁表格列，OCR 時為分類文字框在原始 words 的索引）和 context。context 要有 project、deposit、estimate（既有 EstimateSet 契約）、table_type 及 oxide_basis，另可提供 mreo_definition、same_sample_basis、not_reported。邊界品位以數字、單位、基準三者組成，缺一送審。
- 固定回放目錄需要 `route.json`、`extract.json`，啟用升級時另備 `escalate.json`。參考[合成範例](tests/fixtures/llm/)。預設範例僅供合成案例，不能拿它的輸出估計真實模型表現。人工重匯檔包含非空 `reason` 和符合 [Candidate](src/extraction/llm_provider.py) 的 `candidate`。保持原 job、來源及發布事件不變。
- 外部推論須另備 llm extra、有效模型及服務授權，明確使用 `--mode live`。全文件分流可能逐頁發出請求。只有 VERIFIED 且允許外部處理的文件才能送出。選配 `--escalation-model` 只適用獨立評測，不變更儲存庫預設值。這次未核實模型服務可用性，也未使用外部推論。

## 實測與限制

方法採用[欄位對照](tests/fixtures/extraction/reference.json)與[逐文件結果](tests/fixtures/extraction/local_run.json)。五份文件共 372 頁均核對本地權限、PDF SHA-256 及 Week 4 的版面與 OCR 來源。兩份文件的指定頁另做欄位抽查。兩次重播結果相同。人工指定頁、表、專案及氧化物基準，使用原生格位及 OCR 框依表頭讀取。沒有雙人仲裁，選樣及規則開發看過原文。未使用獨立保留集。

|文件|抽查分母|結果|
|---|---|---|
|Cummins Range 第 2 頁|Rare、Phos 兩區的 Indicated 和 Inferred，噸位及 TREO + Y2O3|8／8 一致，排除 Combined 和總計|
|Splinter Rock 第 86 頁|6 列圖片表的噸位、TREO、MREO|18／18 一致，僅核對原值與單位，未驗證氧化物籃子的跨案可比性|
|Mt Mansbridge、North Stanmore、Iluka|未建立同型欄位標準答案|排除探勘對照、橫向年度比較／儲量及重礦砂報表，沒有計成成功|

- KPI-02～04 僅有局部、已定位表格的本機結果，TP 26、FP 0、FN 0。這不衡量完整選頁、版本和情境識別或外部 LLM。授權只涵蓋本機，沒有實際人工修正後的獨立成績，故後測為 null。
- KPI-05 抽查 10 個 Mt、16 個 ppm，未見單位錯誤。百分比和 kt 換算另由 T05、T06 合成測試覆蓋。KPI-06、07 的正式入庫分母尚不存在，KPI-08 只驗證合成版本與分區案例。未將這些工程測試標成整體研究驗收通過。
- KPI-15、16 及 T05～T15、T21、T22 的工程測試已通過。Python 3.11、3.12 各 369 項通過，0 失敗、0 跳過。Ruff、mypy、鎖檔與 JSON Schema 重產比對均通過。pytest 禁止網路，測試外部介面使用注入的本機替身。沒有外部模型或 GIS 呼叫。

下列獨立評測命令的 `--mode live` 只啟用本地原檔重播。此腳本不建立模型客戶端。PDF、權限清單和 Week 4 解析檔不隨儲存庫發布。

```bash
PYTHONPATH=src uv run --offline --frozen python tests/evaluation/verify_week5.py \
  --mode live --directory data/validation --rights data/rights.json \
  --run data/week4/run-001 --output data/week5/local_run.json
uv lock --offline --check
uv run --offline --frozen ruff format --check .
uv run --offline --frozen ruff check .
uv run --offline --frozen mypy src
uv run --offline --frozen pytest -q
```
