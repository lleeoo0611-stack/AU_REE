# AU_REE v3.1｜Week 4 版面、跨頁與 OCR

本週只產生候選頁和原文證據。未做 LLM 抽取、單位換算或資源量核可，沒有寫入 GeoPackage。下游仍須跑完整 INV-01～11。原文、模型輸出與權限檔只放私有目錄。

## 實作與證據

- [docling_parser.py](src/extraction/docling_parser.py) 只接收本地 PDF 位元組。Docling 以 CPU、TableFormer ACCURATE 和 cell matching 執行，關閉內建 OCR，避免混入基線。拒收部分成功和有錯誤的轉換。兩個引擎都先核對 [資產清單](config/extraction_assets.json) 的檔案 SHA-256，pytest 不會初始化模型。
- [table_parser.py](src/extraction/table_parser.py) 以頁碼、物件參照、原文與框定位。PDF 頁碼從 1 起算，框以左上角為原點、單位為 PDF point。列欄從 0 起算，終點不含。保留原始 Docling JSON，含合併格、單位、註腳與圖塊。未明確連到表格的註腳留在頁上，避免自行指定所屬表。
- 跨頁先比較上一頁最後一表和次頁第一表的標題、分節、位置、表頭路徑與欄數。重複表頭允許換序。明確續表可承接表頭。JORC Table 1 無表頭時，須同節、上一表具完整三種欄名，且每欄左界誤差不超過表寬 3%。欄數破損或頁碼不明不強接。每段保有自己的列欄與表頭來源。
- INV-02 與 T04 透過既有 `treo_columns` 按階層表頭解析相鄰欄位，拒絕歧義。遇下一組氧化物表頭停止沿用前段標籤。原格中單位和數字黏合時仍保留原格。INV-11 所需的最終 Evidence 與單位解讀留給後續核可程序。
- [ocr_router.py](src/extraction/ocr_router.py) 對疑似掃描、亂碼、預期表格缺失、具資源線索的圖片與數字欄缺漏做頁級分流。另讀 PDF 影像物件，以涵蓋 Docling 判為空表的內嵌點陣圖。PaddleOCR 以兩倍比例渲染，回傳辨識框、文字和信心，不覆蓋基線格位。空結果保留並列報，引擎異常會中止。OCR 框尚未等同核可的表格格位。
- [pipeline.py](src/extraction/pipeline.py) 沿用 Week 2 的本地授權檢查，核對原檔完整 SHA-256、Docling 來源短雜湊和連續頁碼。每次使用新的執行目錄，按完整 SHA-256 分資料夾。保留 `layout.json`、`links.json`、`source.json`、`ocr.json`。來源或版面及資產清單雜湊衝突時拒絕重播。寫入一律使用新檔。
- [evaluation.py](src/extraction/evaluation.py) 以資源量或儲量、分級、噸位、品位、邊界品位、估算章節等文字線索篩頁。兩組共用規則。混合組額外納入信心 ≥ 0.60 的 OCR 文字。選頁器不讀標準答案。漏跑任何一頁或任一預定 OCR 路由都不能出總分。

## 標註口徑與限制

[Week 2 書目及原始連結](tests/fixtures/golden/split.json) 的 validation 五件全部納入。[Week 4 頁級標註](tests/fixtures/layout/validation.json) 另鎖完整雜湊、頁數及關鍵頁，未改寫 Week 2 快照。先以原始 PDF 的文字和版面判讀，之後間隔核對。沒有獨立雙人仲裁。未開啟 holdout。文件包括資源量更新、探勘公告及年報，部分為重礦砂或儲量揭露，不能視為五份獨立稀土 MRE。

按實體 PDF 頁計，納入報告主體的定量資源量或儲量、分級與估算邊界品位、噸位品位曲線、年度存量與變動，以及 JORC Table 1 第 3、4 節和續頁。重複披露在不同頁各計一次。單純引述、同業類比、預期里程碑、探勘截距、方法與採樣章節、會計準備金、沒有列入正式估算的物料描述均不列入。頁面屬性不代表該專案已通過評分資格。

|文件鍵|判讀依據|關鍵頁|
|---|---|---|
|6173995|Cummins Range 更新、分級與 Table 1 第 3 節|1、2、5、6、12、33–41|
|6534161|Mt Mansbridge 探勘，其他礦床僅為類比|無，保留誤報|
|7745313|Splinter Rock 年報，含嵌圖|4、14、86|
|7754612|North Stanmore 資源量與儲量，包括重複披露|5、9、41|
|ILU-2025|Iluka 礦砂年度存量、變動及 JORC 分類|165、167–170|

KPI-01 按文件與頁碼配對，合併計算 TP / (TP + FN)，門檻為 99%。同步報告 TP / (TP + FP)。分母 0 記為無法評估。單一文件可能提供多個相關頁，頁面召回率不能解讀為新專案的成功率。Week 5 才檢驗欄位 Precision 和 Recall。

RQ1 另以 [14 個人工位置探針](tests/fixtures/layout/probes.json) 檢視 Splinter Rock 第 86 頁 7 列噸位及 TREO。以原圖辨識地點和數值，框中心須在目標水平 ±10、垂直 ±6 點內，字串須逐字相同（含千分位）。這是單頁診斷，選取時已知該頁有嵌圖。不能推論其他表格的欄位準確率。

## 離線重播

專案根目錄執行。一般檢查不需 PDF、帳密、引擎或權重。

```bash
uv lock --offline --check
uv run --offline --frozen ruff format --check .
uv run --offline --frozen ruff check .
uv run --offline --frozen mypy src
uv run --offline --frozen pytest -q
```

模型整合另備 Linux CPU 的兩個 Python 3.12 環境，避免 OpenCV 套件相互覆蓋。安裝時可用 `uv export --frozen --no-dev --extra documents --no-emit-project` 及 `--extra ocr` 分別取得鎖定清單。Docling 環境採 2.159.1、docling-core 2.110.0、docling-parse 7.29.1、docling-ibm-models 4.0.6、PyTorch CPU 2.15.0 和 torchvision CPU 0.29.2。OCR 環境另備 PaddlePaddle 3.2.2、PaddleOCR 與 PaddleX 3.8.0、pypdfium2 5.15.2、opencv-contrib-python 4.10.0.84。本次 CPU 環境的 PaddlePaddle 3.3.1 搭配 oneDNN 產生 PIR 屬性錯誤，採已驗證的 3.2.2。平台後端不改專案核心依賴。

權重僅在安裝階段按清單預先取得。各檔上游路徑為 `https://huggingface.co/{repo}/resolve/{revision}/{file}`。存到 `$ASSETS/{repo 內斜線換成兩個連字號}/{file}`。目錄包括 Docling Heron、TableFormer accurate、PP-OCRv5 mobile detection 和英文 mobile recognition。執行階段不下載。以下變數指向已準備的環境、資產與本地檔案。

```bash
export PYTHONPATH="$PWD/src"
export OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
export DOC_PY="$PWD/data/docling/bin/python" OCR_PY="$PWD/data/paddle/bin/python"
export ASSETS="$PWD/data/weights" RUN="$PWD/data/week4/run-001"
"$DOC_PY" tests/evaluation/verify_offline.py --assets "$ASSETS" --stage layout --run "$RUN/smoke"
"$OCR_PY" tests/evaluation/verify_offline.py --assets "$ASSETS" --stage ocr --run "$RUN/smoke"
```

整合測試使用程式產生的文字與點陣 PDF，透過 Python audit hook 禁用 DNS、connect 及 sendto。它檢查原生頁、掃描分流、資源頁辨識和數值復原。真實文件僅在取得本地使用與保存權限後執行，`--mode live` 只啟用本地真實評測。以 Week 2 的 key 命名 PDF，`rights.json` 依 key 提供 `ingestion.local_importer.Rights`，無權限即停止。每次重跑請換新 RUN。

```bash
opts=(--mode live --assets "$ASSETS" --run "$RUN" --directory data/validation --rights data/rights.json)
"$DOC_PY" tests/evaluation/verify_layout.py "${opts[@]}" --stage layout
"$OCR_PY" tests/evaluation/verify_layout.py "${opts[@]}" --stage ocr
"$DOC_PY" tests/evaluation/verify_layout.py "${opts[@]}" --stage report
"$DOC_PY" tests/evaluation/verify_t04.py --mode live --assets "$ASSETS" \
  --directory data/development --rights data/rights.json \
  --gold tests/fixtures/golden/7752458.gold.json
```

前兩階段可加 `--key` 逐件執行，報告階段固定查完整五件。T04 使用開發集的相鄰欄位做受控重排，交換的是解析後的邏輯欄位，原始 PDF 和物理框不變。

## 2026-12-16 實測紀錄

完整驗證集共 372 頁。兩組的預測頁集合相同。下表的命中與誤報數適用兩組。[頁級評測明細](tests/fixtures/layout/week4_run.json) 列出兩組逐件 TP、FP、FN、OCR 路由及跨頁分組，可由離線測試重新計算分數。只有在上述模型環境和授權資料齊全時才能重跑推論。

|文件鍵|頁數|OCR 頁數|命中／標註|誤報|頁面精確率|
|---|---:|---:|---:|---:|---:|
|6173995|41|13|14／14|12|53.85%|
|6534161|13|3|0／0，召回率無法評估|2|0%|
|7745313|88|10|3／3|7|30%|
|7754612|54|1|3／3|3|50%|
|ILU-2025|176|14|5／5|3|62.50%|
|合計|372|41|25／25|27|48.08%|

- **KPI-01 通過。** 兩組各選出 52 頁，召回率 100%，漏頁 0。樣本只有 25 個正例，其中 14 頁來自同一份文件。寬鬆規則也會選入方法、探勘及其他提及資源量的段落，仍需逐頁核實。不能外推長期召回率達 99%。
- **RQ1 的局部效果。** 第 86 頁有可搜尋的資源量標題，但 Docling 的表格沒有格文。混合組在相同位置由 0／14 提升至 14／14。頁面命中沒有提高。41 頁 OCR 都有回傳，並非全部內容已驗對。Iluka 第 71–73、77–82、93 頁因 U+F0B7 項目符號觸發亂碼規則，增加 10 頁處理量，本次保留原規則與成本。
- **版面與追溯。** 共 308 個表格區塊，17 組跨頁連結，59 個註腳區塊。抽查 Cummins Range 第 2 頁的資源量註腳、第 16–19 與 19–21 頁兩組不同表格、第 33–35 頁 Table 1 第 3 節。第 36–37 頁欄數變化，未推定表頭，第 37 頁空格文觸發 OCR。Docling 對部分密集表回報未配對的文字格，不能把區塊數解讀成完整抽取的表數。原始來源與頁框可供追查。
- **T04 部分驗收。** 合成雙層表頭換序測試通過。開發集 Koppamurra 2026 第 19 頁兩欄四列，原文對照 8／8，邏輯欄序對調後 8／8。五份驗證報告沒有可核對的 TREO 與扣鈰相鄰欄組，驗證集 T04 無法評估，仍缺含此表型的獨立樣本。未挪用保留集。
- **重播條件。** 本次先以相同 Docling 設定產生本機 JSON，再核對來源並由正式管線載入。6173995、6534161、7745313 使用 3 個 CPU 執行緒，其餘使用 1 個。OCR 使用 1 個執行緒，依文件分批執行。原始文件取得與安裝曾連網，解析和 OCR 均在本機執行，未傳送文件至外部模型。未提交原始文件、完整解析結果、權限檔或權重。
