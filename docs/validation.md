# 研究驗收紀錄

[操作與架構](../README.md) · [研究規格](../PLAN.md)

本頁集中保留各功能的證據、樣本界線與重播方式。歷次數字按當時樣本與版本解讀，示例路徑已改成功能名稱。下方為歷史紀錄，正式操作以 README 為準。

## 研究文件取得、引用追蹤與專案缺口（2026-12-17）

P5.1 與 P5.2 擴充[前次試點](https://github.com/lleeoo0611-stack/AU_REE/tree/87efe739f3499c64ffe6f6425976c21c4ddf05e2/tests/evaluation)。P5.3 是全文資源表候選抽取及交叉核對，P5.4 是跨專案留出評測，P5.5 是混合版面候選回歸，P5.6 驗證資源分類、單位與估計情境。P5.3 至 P5.6 只用於研究。未新增正式資源量或排名。

### P5.1　逐案缺口

[逐案矩陣](../tests/evaluation/coverage.csv)包括西澳 13 案、南澳 4 案，每案 25 欄，共 425 格。以 UUID 連結清冊、GIS 觀測與歷史抽取結果。單頁只匹配同一發行人的一個清冊專案才納入欄位搜尋。既有欄位的核對結果優先，全文新候選另列，不用搜尋命中消除歷史衝突。

|資料狀態|格數|解讀|
|---|---:|---|
|INSUFFICIENT_EVIDENCE|170|前次 181 格。目前缺證，不能判定原文未報。|
|SEARCH_HIT|162|前次 151 格。MREO 有 6 案、NdPr 有 10 案出現名稱，尚須確認分母和單位。|
|OBSERVATION_ONLY|68|既有 GIS 研究觀測，未推斷權屬或實際運距。|
|LITERAL_ONLY、MASS_PASS|13、6|沿用試點目標列的原值和含量驗算。6 格來自兩列。|
|BASIS_CONFLICT、UNIT_CONFLICT、EXTRACTION_FAILED|3、1、2|保留基準衝突、單位衝突和未抽出的欄位。|

按優先工作分為 8 案查範圍、5 案補資源量披露、2 案辨認資產類型、2 案解決衝突。registered 是已註冊且命中專案的不同 PDF 數，documents 再含本機觀測，including_baseline 再納入舊試點代表文件。跨專案共用文件不可直接加總。

### P5.2　多文件與公告引用

|範圍|[實測結果](../tests/evaluation/document_metrics.json)|
|---|---|
|[事件清單](../tests/evaluation/document_sources.csv)|沿用 MarkitDigital 12 家公司 60 筆近期清單、發行人索引及授權文件，擴展 InvestorHub 與本機來源。按技術公告、年報、季報、簡報及引用取得，未窮盡歷史公告。|
|已註冊|154 份不同 PDF，前次 109 份。其中 InvestorHub 137 份，本機核實發布事件 17 份。起始 133 份、第一層追蹤 20 份、第二層 1 份。|
|搜尋範圍|另有 3 份觀測，共 157 份 6,324 頁，155 份有同公司專案命中。17 案都有已註冊文件，前次為 10 案。17 案至少兩份可搜尋，前次為 15 案。16 案至少兩份已註冊。Grass Patch 只有一份，另一份為公司委託研究。其餘兩份觀測是英國年報。|
|受限|12 個 MarkitDigital 來源在前次因檔案限制排除，本次保留 SOURCE_RESTRICTED。執行 coverage 正確回傳 1，沒有讀取受限內文。|
|[引用候選](../tests/evaluation/citation_candidates.csv)|1,124 次 ASX 日期樣式命中。44 次相鄰標題符合，98 次只有唯一日期候選。這 142 次中有 141 次對應 41 個已註冊事件，1 次對應受限事件。可能包含頁首、轉述或重複提及。|
|[待搜尋日期](../tests/evaluation/reference_search.csv)|982 次未在可用清單取得候選，按發行人與引用日分成 535 組。另以 11 家、46 份 ASX 年度清單核對，[344 組單筆、160 組多筆、31 組查無](../tests/evaluation/announcement_matches.csv)，沒有缺年度清單。保留原始缺口，同日唯一不等於證實引用。|

[本機公告事件](../tests/evaluation/release_sources.csv)中，14 筆以 ASX 年度索引核對發行人、期間、標題關鍵詞、頁數及雪梨發布時間。3 筆 Cobra 半年報以 Investegate 的 RNS 索引核對倫敦時間、全文日期和發布識別碼。將 PDF 與公告各自轉成小寫英數詞，以 PDF 不重複的連續八詞片段為分母，三份重合率依序為 84.141%、86.329%、87.069%，均超過 80%。上述對應只定位公告事件，無法證明各站檔案逐位元相同。下載網址的檔名不可充當交易所識別碼。引用配對排除 LSE 候選和已知同檔轉載。

### P5.3　資源表抽取與交叉核對

[主讀取器](../src/extraction/resource_tables.py)讀取完整文字版面，按表題、表頭、單位和字元範圍對齊。跨頁只延續明確同號續表。噸位與 TREO 需同列成立，品位、扣鈰、含量、氧化物合計及佔比分開保存。依 INV-01～INV-04 核對適用的單位、語義與數值規則。這個研究步驟不驗收完整估計情境或全部發布條件。

- [逐文件](../tests/evaluation/table_documents.csv)統計 154 份，32 份出現 337 列候選，含 92 列總計、小計或合併分類。版本、分區及重刊均可能重複。126 列通過 2% 含量驗算，164 列只有讀值，47 列衝突，其中 38 列超差、9 列噸位為零。另拒收 307 個位置，其中 269 個表頭或單位不明、37 個多重分類、1 個重複表頭。
- [核對結果](../tests/evaluation/table_metrics.json)中有 278 列在 pypdf 文字層唯一且連續出現。這只核對文字順序。68 列非彙總明細同時通過含量驗算和文字核對。再要求單一專案線索且未觸發分類或比較表警示，剩 48 列，集中於 Yangibana 38 列和 Browns Range 10 列，並非 48 筆獨立估計。另有 4 列 MREO 佔比，沒有可直接對應的 MREO 品位。未推算缺值。
- [逐專案](../tests/evaluation/table_projects.csv)有 6 案出現主候選，30 列不能唯一對應。另列 159 筆補充線索，含 63 筆合併氧化物、57 筆其他表格、24 筆分欄、2 筆期間、13 筆敘述。只排除主候選已占的物理行。新增線索涵蓋 Splinter Rock 與 Mangaroon，不納入主讀取器的準確率。
- [既有任務回歸](../tests/evaluation/table_regression.json)用先前 10 個目標的文件、頁、行範圍與整組欄位指紋檢查候選涵蓋。3 個目標在主候選中，另 6 個在補充線索中。只有 6 個目標同時有相符的單一專案線索。Mangaroon 的多組含量與單位衝突保留。此處僅問候選中有沒有原值，未以答案挑選輸出。
- 新帳本出現 487 個不同警示鍵。其中 38 個為 PROJECT_UNRESOLVED，分別來自 30 個主候選位置和 8 個補充位置。相同位置可有多種異常，不能據此推算失敗列數。來源、原值、單位、表頭及異常紀錄均留在本機。正式 GeoPackage 前後 SHA-256 相同。

[本機模型讀值比對](../tests/evaluation/table_readback.json)對出現主候選的 32 份文件各取第一列非彙總明細，包含 2 列驗算衝突。兩種 Qwen2.5 Instruct Q4_K_M 模型各讀 32 次相同的原始表頭與整列，用同一組來源數字限制輸出，不提供已選欄值。1.5B 的噸位 16 筆、TREO 23 筆、兩欄 15 筆與讀取器一致。7B 分別為 25、23、21 筆。三方同時一致 11 筆。這是已定位資料的讀值一致性，共用同一版面，無法獨立證明表頭、單位或專案歸屬正確。未以模型更改原值或驗收結果。

### P5.4　固定讀取器後的跨專案評測

先在 GitHub 固定[讀取器與相依規則](https://github.com/lleeoo0611-stack/AU_REE/commit/ba949ae4be2759256a2546bec09f0dc6a8b78e91)，再按發行人、文件類型與資源量詞彙選取[7 份測試文件](../tests/evaluation/table_transfer_set.json)，合計 1,000 頁。比對試點、原黃金集、回歸集、前次留出與文件索引的專案識別碼、名稱及已知別名、發行人、檔案 SHA-256。單一標註者先核讀原表，逐列檢查來源與數字順序，先封存答案再跑預測。沒有第二位標註者，亦沒有做母體隨機抽樣。

- JORC 子集含巴西 Ema、Rocha da Rocha、Colossus 和安哥拉 Longonjo。另列巴西 Tiros 的 NI 43-101 報告。澳洲維州 Goschen 與南非 Phalaborwa 為負對照，未找到同時符合欄位和分類的表列。此組沒有 WA／SA 的新正樣本，不能推估兩州整體表現。
- 只測完整文件的主讀取器，不提供公司、目標分類、頁碼、行號或答案，也不使用補充線索。納入明示分類、合併分類、小計、總計及換行的礦產資源量，要求同一筆同時有明確的礦石噸位和完整 TREO 品位。排除純敘述、儲量、勘探目標、同業對照、邊界品位敏感度表及只有含量或混合基準的列。不同位置的重刊各自計分。
- 以專案對應文件、頁、行、分類、欄位、原數字與精度、原單位、標準化值和目標單位計分。錯值同時計一次 FP 和 FN，重複提案只配對一次。以 PDF 內容和位置綁定每格指紋。缺乏正樣本的文件不計入專案平均，誤報仍計入整體。

|[實測結果](../tests/evaluation/table_transfer_metrics.json)|完整命中列|TP|FP|FN|Precision|Recall|F1|
|---|---:|---:|---:|---:|---:|---:|---:|
|4 份 JORC|35／137|70|14|204|83.33%|25.55%|39.11%|
|1 份 NI 43-101|16／24|32|2|16|94.12%|66.67%|78.05%|
|2 份負對照|0／0|0|0|0|無分母|無分母|無分母|
|全部|51／161|102|16|220|86.44%|31.68%|46.36%|

有候選的參考頁 7／13。噸位與 TREO 各為 51 TP、8 FP、110 FN。正樣本專案平均 F1 為 38.23%。依序移除一份報告再算整體 F1 的範圍為 39.11%～58.97%，不涉及重新訓練。Rocha da Rocha 單案佔 107／161 列。Longonjo 與 Colossus 的並排正文和合併分類完全漏抽。8 筆多餘提案中 4 筆為同業比較，4 筆將 Total 與明細分類混淆。

本次未達 KPI-02～04 的 95% 目標，亦不能推論 KPI-05 全域零換算錯誤。後加的分類與比較表警示只用於試點的風險隔離，未回改留出分數。此測試集下次僅可作為回歸資料。下一次獨立驗收應另備未參與開發的澳洲專案，涵蓋跨欄表頭、跨頁續表、同業比較及不同計量基準。

### P5.5　混合版面候選回歸

[評測工具](../tests/evaluation/vertify_layout_recovery.py)分開檢查選頁、數值組合、舊讀取器回歸與來源格位。沿用已公開結果的七份報告進行開發回歸，包含兩份負對照。原留出分數與固定讀取器保持原樣，這組資料不能再次用作獨立驗收。

- **選頁。** 逐頁掃描完整 Poppler 文字，只有在決定是否傳給 Docling 時使用頁面訊號。未提供目標頁、專案、分類、原始行號或答案。選頁後另讀前後文、短文字及亂碼頁。既有五份驗證文件共 372 頁，選出 122 頁，涵蓋 25／25 個標註頁。未量測新 WA／SA 專案的泛化能力。
- **候選。** 同一 PDF 的頁碼、Poppler 原始行號、噸位與 TREO 數字字串（含原有精度）須同時吻合，每個參考位置只可配對一次。同一行的複合欄位按實際出現次數比對。無唯一行號亦計入未配對提案。重刊按物理位置計數，不能據此加總資源量。分類、單位與估計情境未列入此結構指標。
- **舊版與來源。** 比對舊讀取器相依檔案、全文版面及完整預測指紋，確認舊候選全部保留，另以原有嚴格規則重算舊版完整命中列。逐解析器將字元範圍切回 Poppler 行、Docling 儲存格或 Paddle 文字框，包含衝突與重複偵測的證據。異常依頁面、表格與來源列保存。即使兩種解析器相符也可能共用錯誤的文字層。
- **試點成本。** 以 P5.3 相同的清單、收據與授權檔逐份重跑 `poppler`、`route` 和 `locate`，154 份已註冊 PDF 共 6,160 頁，146 份合計選出 2,197 頁，涵蓋舊版 337／337 列候選的頁面。未納入三份僅供觀測的文件。這批只做選頁檢查，未將 2,197 頁全部送入 Docling。

|[回歸統計](../tests/evaluation/layout_metrics.json)|標註頁命中|數值組合命中|候選總數|未配對|
|---|---:|---:|---:|---:|
|4 份 JORC|11／11|137／137|169|32|
|1 份 NI 43-101|2／2|24／24|24|0|
|2 份負對照|無分母|無分母|0|0|
|全部|13／13|161／161|193|32|

共 1,000 頁，396 頁進入 Docling，辨識出 265 個表格區域，102 頁另觸發 PaddleOCR。達到 13／13 頁、至少 153／161 組數值、保留先前 51／51 列完整命中、來源範圍 568／568 可回讀的門檻。284 份來源讀值中，有 16 組候選同時具備三種讀取器的證據。使用相同快取在 Python 3.11 與 3.12 重播計分，統計檔逐位元組一致。

**限制。** 193 組候選僅 161 組能配對（83.42%），其餘 32 組中有 1 組無法唯一定位原始行。仍有 2 個空表格區域，例如 RAN 第 356 頁觸發 OCR 後可讀到文字框，仍無法還原完整格位。數值組合全數命中不代表資源量抽取準確率達 100%。原 P5.4 的分類、單位與標準化結果維持原值。新版輸出僅供研究，正式發布 0 筆。

重播使用 Poppler 25.03.0、Docling 2.159.1、Heron、TableFormer ACCURATE、cell matching 開啟，另以 PaddleOCR 3.8.0、PaddlePaddle 3.3.1 和本機 PP-OCRv5 偵測及英文辨識權重處理觸發頁。只在持有合法原件和本機使用權時執行下列 Bash 命令。`TRANSFER` 存七份以 SHA-256 命名的原件，`ANNOTATIONS` 是原封存標註，`VALIDATION` 與 `GRANTS` 是原五份驗證文件目錄及其權利檔。前兩步需要已校驗的本機資產，最後一步只讀快取與原件。真實資料及快取不隨公開 Repo 再發布。

```bash
export PYTHONPATH=src:tests HF_HUB_OFFLINE=1
script=tests/evaluation/vertify_layout_recovery.py
inputs=(--directory "$TRANSFER" --local-rights-confirmed --cache "$D/page-cache")
"$DOC_PYTHON" "$script" "${inputs[@]}" --stage layout --assets "$ASSETS"
"$OCR_PYTHON" "$script" "${inputs[@]}" --stage ocr --assets "$ASSETS"
uv run --offline --frozen python "$script" "${inputs[@]}" --stage score \
  --annotations "$ANNOTATIONS" --validation-directory "$VALIDATION" \
  --validation-rights "$GRANTS" --output "$D/layout_metrics.json"
```


### P5.6　資源表語義與單位回歸

[評測工具](../tests/evaluation/vertify_table_semantics.py)先核對 P5.5 的七份逐文件版面證據雜湊，再以 P5.4 的原始評分規則檢查文件、頁、實體行、分類、數字精度、來源單位、標準化值與目標單位。先完成判讀，再讀取封存標註核對未配對項。每個位置只計一次，錯值同時計 FP 和 FN。保留 P5.4 的獨立評測，未以本次開發回歸改寫舊分數。

|[回歸結果](../tests/evaluation/semantic_metrics.json)|候選|完整命中列|欄位 TP|FP|FN|
|---|---:|---:|---:|---:|---:|
|4 份 JORC|169|137／137|274|0|0|
|1 份 NI 43-101|24|24／24|48|0|0|
|2 份負對照|0|無分母|0|0|0|
|合計|193|161／161|322|0|0|

- 在這組開發資料內，兩個受檢欄位的 Precision、Recall、F1 均為 100%，322 個單位及數值指紋無差異。13／13 個標註頁命中，先前完整命中的 51 列全數保留。32 個未配對提案分為同業比較 26、儲量總計 4、增減量 2。候選及其判讀全部保存。
- 161 列包含 105 列分類明細、6 列合併分類、3 列小計及 47 列總計。明細仍可能是礦區彙總，且重刊會按不同位置計分。6 列有明示期間，155 列未辨識出特定情境。原始情境線索只供查證，本次未驗證主情境、唯一專案歸屬、估計版本或可加總性。
- **外推限制。** 這組資料已參與規則開發，單一專案佔 107／161 列，沒有新的 WA／SA 正樣本。不能將這次結果視為 KPI-02 至 KPI-05 的新獨立驗收。未呼叫外部 LLM，未發布資源量或排名。

**澳洲驗證文件。** 另外重播五份既有驗證文件的全頁 Docling 與 PaddleOCR 證據，共 372 頁。10 組候選中 8 組未解決、2 組排除，沒有符合嚴格文字行定位的讀值。Splinter Rock 掃描表的 7 列均可對齊分行單位，與 14 個既有數字位置探針比對命中 14／14。因缺少 Poppler 行號而全數隔離，其中總計列另有多重分類標籤。探針只測位置及數字，沒有完整的專案級標註。

**試點純文字批次。** 使用 P5.3 同一組 154 份已註冊原件（6,160 頁）與獨立帳本副本，執行 README 的 `--native-semantics`。涵蓋 337 列原有候選及 2 組行內複合數值。339 組中，32 份文件合計保留 264 組研究讀值，58 組未解決，17 組排除（16 組跨期比較、1 組增減量）。原有 38 筆質量平衡異常與 9 筆零噸位標記均保留，其中 5 筆也屬跨期比較。原始列、逐文件及逐專案輸出的 SHA-256 均未變。未在這批文件執行全量 OCR，亦沒有足以計算 Precision 或 Recall 的逐列標註。

**重播。** 需要上節相同的合法原件、原封存標註及私有頁面快取。`VALIDATION_RUN` 是五份驗證文件先前完成的全頁版面與 OCR 目錄，`$D/text` 為純文字批次的輸出。兩個 Python 版本在相同輸入下產生逐位元組一致的統計檔。公開檔只含統計與綁定來源的指紋。未持有原件時可用 `pytest -q tests/test_semantic_metrics.py` 離線核算分數。

```bash
PYTHONPATH=src:tests uv run --offline --frozen python tests/evaluation/vertify_table_semantics.py \
  --mode live --local-rights-confirmed --directory "$TRANSFER" --cache "$D/page-cache" \
  --annotations "$ANNOTATIONS" --validation-directory "$VALIDATION" \
  --validation-rights "$GRANTS" --validation-run "$VALIDATION_RUN" \
  --native-output "$D/text" --output "$D/semantic_metrics.json"
```

### P5.7　影像證據、版本選取與獨立驗證

**結論。** 工程檢查通過，跨專案抽取未達標。凍結讀取器在新澳洲樣本命中 0／16 列、0／32 欄。沒有新增正式資源量，也未改寫舊版統計。

#### 原頁影像回歸

[重播工具](../tests/evaluation/vertify_image_evidence.py)使用既有五份澳洲驗證件共 372 頁，重讀已核對 SHA-256 的 PDF、全頁版面及 PaddleOCR 證據。對帶 OCR 數字證據的頁面另用 Poppler 25.03.0 灰階渲染和 Tesseract 5.5.0 英文整頁辨識。兩套引擎共用原始頁，錯誤可能相關。信心門檻與框配對方法見 [操作說明](../README.md)。

- [影像結果](../tests/evaluation/image_evidence_metrics.json)僅 Splinter Rock 第 86 頁有可核對的 OCR 候選。14 格字面一致，13 格通過圖框及雙引擎信心門檻，6／7 列兩格均通過，另 1 列的噸位讀值信心不足。各列原有的無文字行號問題都保留。這是已知頁面的開發回歸，無法推估掃描報告整體準確率。
- 兩個 Python 版本的統計與核對指紋相同。公開檔不含原件、OCR 字串、影像或字框。私有匯出與正式發布維持分離。

#### 新澳洲文件的獨立抽取測試

[封存清單、公開來源及逐格指紋](../tests/evaluation/australian_transfer_set.json)記錄上一版 [d26e876](https://github.com/lleeoo0611-stack/AU_REE/commit/d26e8761db2f2c3f49fbf47ab3a6ef7c3fd46e8e) 讀取器與規則雜湊。以發行人、專案 UUID、名稱、已知別名和 PDF 雜湊排查試點及舊評測重疊。按公告標題與公開可得性取樣。先選定三份，稍後另取得一份西澳補充件。兩批分列，也提供合計。標註依原表上下文與 Poppler 實體行製作，於查看候選前封存。沒有第二位標註者。未依這組結果修改凍結讀取器。

[全文重播](../tests/evaluation/vertify_australian_transfer.py)只給文件，沒有給目標頁、資源列或答案。採 P5.4 的欄位比對規則，限明示分類且同時有礦石噸位與完整 TREO 品位的資源表。多個年度並排共用同一行時，舊的位置鍵無法分辨年度，列為範圍外的壓力案例。任何範圍外的讀值仍算誤報。僅保留同一來源及位置綁定的指紋供離線重算。

|樣本|全文頁數|版面頁數|OCR 頁數|參考列|候選判讀|
|---|---:|---:|---:|---:|---|
|Jupiter，WA|39|38|12|2|30 組未解，分類均無法確認，其中 14 組涉及多個邊界品位|
|Sybella，QLD|26|25|11|0|0 組。不同邊界品位的敏感度表作負對照|
|Donald，VIC|254|159|37|0|排除 4 組儲量。以重礦物為分母的 TREO 百分比不能直接當作原礦品位|
|追加 Salazar，WA|39|38|8|14|1 組未解，未對應正確列|
|合計|358|260|68|16|31 組未解、4 組排除、0 組可用讀值|

- Jupiter 第 1 頁兩列分類與數字上下分行，原單位為 Million Tonnes。第 4 頁跨期表，以及第 3、19 頁多邊界品位表排除。Salazar 第 7 頁含兩礦床、分區小計與總計共 5 列。另 9 列來自第 8–10 頁次要礦種資源表中明確揭露的礦石量與 TREO。部分範圍重疊，只計抽取位置，禁止相加。
- [評測結果](../tests/evaluation/australian_transfer_metrics.json)實際 TP 0、FP 0、FN 32，召回率及 F1 為 0。沒有預測，精確率為 null。初始組漏 4 欄、補充組漏 28 欄。僅兩個正例專案，均在西澳，沒有南澳新樣本。不得將這組或先前的回歸值外推至全澳。
- 事後定位表明，5 個參考頁均已選入，且每頁都有版面表格。只有 1 個參考行出現同位置候選，分類仍未解。Jupiter 的參考頁有跨行分類、欄頭和行定位問題。Salazar 的 4 個參考頁均出現 `UNRESOLVED_TABLE`，版面評等為 good 或 excellent，均未觸發 OCR。後續應先用合成資料檢查分行分類、帶註腳的表頭、僅以單位作欄名及結構失敗時的備援條件，再另取新專案獨立評測。此四份今後僅供回歸。

#### 主情境與發布

- INV-05、INV-06 與 T12～T14 透過 [選版測試](../tests/unit/test_selection.py)驗證重刊、撤回、局部更新、不同主情境及明確取代。保留原始版本與逐列證據。使用 `./au-ree versions` 可查詢正式快照與未納入原因。
- [發布核對](../src/extraction/publication_readings.py)只接受由已註冊原件及版面重算、唯一且與完整 Job 及 Evidence 相符的研究讀值。另保留既有真實抽取收據、所有欄位、含量驗算、文件範圍與版本檢查。讀值雜湊隨機器判定保存。手改研究輸出、缺少獨立原生文字及 mock 無法放行。
- [離線整合測試](../tests/test_batch_pipeline.py)用合成 PDF 與無網路的 SDK 測試替身驗證成功交易、異常隔離與原庫保全。真實資料僅在本地解析，未呼叫外部 LLM。既有正式 GeoPackage 的 5 筆歷史研究列證據覆蓋 5／5，均不參與計分。檔案 SHA-256 前後均為 `b79c83b89ab9ddf6cd7fb82c2fe85adb40042d5e87f37bf9931c741d3bea9bff`。本次沒有可實測成功發布的新真實樣本。

#### 重播

離線測試以指紋及合成資料核對，不需要原件或模型。真實重播須有本機處理權、Poppler、Tesseract 英文資料與已驗證的離線模型。以下 `AU_DOCS` 放置以 SHA-256 命名的 PDF，`CACHE` 為私有頁面快取，`VALIDATION_DOCS`、`VALIDATION_RUN`、`GRANTS` 對應既有五份澳洲驗證件與逐件權限。使用新輸出路徑。兩個 Python 版本重播的評測 JSON 逐位元組相同。

```bash
export PYTHONPATH=src:tests HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
trial=(tests/evaluation/vertify_australian_transfer.py --mode live \
  --local-rights-confirmed --directory "$AU_DOCS" --cache "$CACHE")
"$DOC_PYTHON" "${trial[@]}" --stage layout --assets "$ASSETS"
"$OCR_PYTHON" "${trial[@]}" --stage ocr --assets "$ASSETS"
python "${trial[@]}" --stage score --output "$D/au.json"
python tests/evaluation/vertify_image_evidence.py --mode live \
  --directory "$VALIDATION_DOCS" --run "$VALIDATION_RUN" \
  --rights "$GRANTS" --output "$D/images.json"
```

### P5.8　跨專案表格泛化修正

**獨立驗收未達標。** 凍結讀取器在新專案命中 1／5 列。修正新發現的版面問題後，13 份文件回歸命中 182／182 列。這 13 份文件都已參與規則開發，下一次獨立驗收須另選未使用的專案。

#### 評測方法與獨立成績

先重播 P5.7，確認原始結果為 0／16 列。以該四份及 P5.6 的七份文件進行開發。另依發行人、公告標題及公開可取得性，預先選定兩份 WA／SA 文件。先準備文字與版面，於 [e42bac6](https://github.com/lleeoo0611-stack/AU_REE/commit/e42bac673cf22cba33782b17424a330a2f0dda3f) 凍結讀取器後才閱覽新表並標註，在檢視預測前封存參考值。沒有第二位標註者。以發行人、專案 UUID、名稱、已知別名及文件 SHA-256 檢查重疊。[來源與指紋](../tests/evaluation/generalization_set.json)綁定兩組舊清單、讀取器與規則。原始 PDF、逐頁快取及標註原值留在本機。

[全文評測](../tests/evaluation/vertify_australian_transfer.py)不提供目標頁或答案給讀取器。每列必須同時明示分類或彙總層級、礦石噸位及原礦 TREO 品位。兩欄各自核對文件、實體頁與數值行、分類、欄位、原始位數、原始單位、換算值及標準單位。未命中計漏報，任何額外讀值計誤報。不同截止品位、同列多期、勘探目標、儲量、同業比較、鑽孔、正文及不同分母不列入正例。

|[凍結結果](../tests/evaluation/generalization_metrics.json)|文件|全文頁|版面頁|OCR 頁|完整列|TP|FP|FN|
|---|---:|---:|---:|---:|---:|---:|---:|---:|
|P5.6 舊回歸集|7|1,000|396|145|161／161|322|0|0|
|P5.7 轉回歸集|4|358|260|91|16／16|32|0|0|
|新樣本合計|2|80|44|36|1／5|2|0|8|

- WA [Cowalinya 公告](https://hreltd.com.au/announcements/zjW6Bm-substantial-increase-in-mineral-resources-at-cowalinya)第 1 頁摘要命中，第 16 頁四列漏報。兩頁均已選入。第 16 頁的跨欄標題被切成兩段，同時有數字註腳、去鈰品位與總品位。Docling 未解出可用欄位，OCR 也未取得唯一表頭。第 4 頁的十個邊界品位情境均未放行。
- SA [Caralue Bluff 公告](https://www.itechminerals.com.au/wp-content/uploads/2022/08/20220818ITMExplorationTargetDefinedatCaralueBluff.pdf)為勘探目標負對照，未產生誤報。新樣本只有一個正例專案，沒有可估計南澳召回率的資料。
- 獨立樣本的欄位精確率為 100%（2／2），召回率 20%（2／10），F1 為 33.3%。只檢查噸位和 TREO，KPI-02 至 KPI-05 的完整驗收尚未通過。未以開發資料沖淡漏報。

#### 修改範圍與回歸

- [跨行分類及彙總](../src/extraction/table_context.py)保留全寬分類標題、原儲存格、分區與小計的佐證。只用相同範圍連續兩列的分類與精確噸位和確認二分類小計，不推算品位。Jupiter 2／2、Salazar 14／14。Salazar 不同礦種表包含重疊範圍，禁止加總。
- [表格欄位](../src/extraction/table_grid.py)與[判讀](../src/extraction/table_semantics.py)按 INV-01、INV-02 保存來源尺度與註腳，拒絕多個可能噸位欄、含量、去鈰及比例欄。全寬標題若切斷括號，還須核對相鄰欄跨度、資源量與截止品位語義、期間及單位。數字註腳須唯一連回原表明示含鈰的總量定義。保留發行人列出的氧化物基準，不由公式重算，也不認定各專案基準相同。
- [語義備援](../src/extraction/document_layout.py)在版面良好但判讀失敗時也能觸發 OCR，每頁最多一次。兩組舊文件的 OCR 頁數由 102、68 增至 145、91。OCR 拆開的分類文字須與同列的結構化證據一致。不同引擎的值、單位或分類有衝突時，仍保留問題。兩次實測都只使用本機 Docling 與 PaddleOCR，沒有呼叫外部 LLM。
- 獨立結果先封存於 [5084d08](https://github.com/lleeoo0611-stack/AU_REE/commit/5084d0851509593c97ac22f3153754663e794272)。修正分段標題和數字註腳後，[開發回歸](../tests/evaluation/table_regression_metrics.json)以原報告雜湊及完整變動文件的預測指紋重建，只有 Cowalinya 的讀值改變。13 份共 1,438 頁，700 頁進入版面分析，272 頁執行 OCR。258 組候選中 182 組符合研究讀值，39 組未解、37 組排除。命中 364／364 欄，零誤報。摘要、分層與總計按位置分開計數，不代表 182 筆互相獨立的資源量。
- 沒有新增正式資料或排名。GeoPackage SHA-256 與 P5.7 相同。下次驗收優先補充南澳正例及未見過的發行人，分列含釔基準、合併分類、不同版面與負對照。

#### 重播方法

[合成表格測試](../tests/test_table_generalization.py)和[分組評測測試](../tests/test_transfer_panels.py)只需離線環境。全文重播需要合法本機處理權、以 SHA-256 命名的 13 份 PDF、Poppler 25.03.0 與已備妥的兩套本機模型。以下使用目前版本的 `--regression`。重現凍結結果時，在提交 `5084d08` 執行相同命令，改用 `--generalization` 及不同的輸出路徑。原 P5.7 命令則對應 `4eacf2e` 和四份原始文件。Python 3.11、3.12 對同一批快取重播，兩次評測各自產出的 JSON 逐位元組一致。

```bash
export PYTHONPATH=src:tests HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
trial=(tests/evaluation/vertify_australian_transfer.py --regression --mode live \
  --local-rights-confirmed --directory "$TRANSFER_DOCS" --cache "$CACHE")
"$DOC_PYTHON" "${trial[@]}" --stage layout --assets "$ASSETS"
"$OCR_PYTHON" "${trial[@]}" --stage ocr --assets "$ASSETS"
python "${trial[@]}" --stage score --output "$D/regression.json"
```

### P5.9　原文揭露、證據等級與估計範圍

[逐列證據](../src/extraction/disclosures.py)把原文 contained TREO、獨立推算值、數學驗算與資料可用性分開。[JORC Code 2012](https://www.jorc.org/docs/JORC_code_2012.pdf)第 26 條要求報告資源分類，合併分類需同時提供各分類細節。若同列金屬或氧化物含量，還須列出相應噸位和品位。研究讀值以分類、原礦噸位和品位為核心，另保存單位、位置與已識別的範圍、情境和腳註。可保留原文未列 contained TREO 的讀值。A 至 D 分級和 2% 界線是 AU_REE 的驗證規則，不能據此判定發行人合規或省略 Table 1 等揭露義務。

- 在隔離帳本重播 154 份已登錄 PDF 的原生文字。339 列候選中，171 列有原文含量證據，126 列符合 2% 規則，38 列超差，7 列因其他問題未能驗算。其餘 168 列缺乏完整含量證據，不直接視為未報。按列分級為 A 62、B 0、C 239、D 38。A 級分布在 11 份文件。單獨的驗算成功不能消除彙總、語義或情境限制。
- [共用規則](../src/domain/checks.py)搭配單位轉換器執行 INV-01 至 INV-04 的單位及相容品位檢查，保留原始定義，未由個別氧化物推造總量。INV-05 與 INV-11 的完整性要求延續。同一文件可支援多個 EstimateSet，須有唯一礦床配對與互斥來源頁。[合成批次](../tests/test_batch_pipeline.py)以一份 PDF 覆蓋兩個估計，測試重跑、換標籤、重複來源和正式交易重驗。不支援同一頁內切分多個估計。
- 歷史正式庫重播前後的 SHA-256 皆為 `b79c83b89ab9ddf6cd7fb82c2fe85adb40042d5e87f37bf9931c741d3bea9bff`。新增正式估計與排名均為零。未呼叫外部 LLM，沒有新實測的正式發布準確率。

### P5.10　比較原生文字、版面、OCR 與表格引擎

[同一組 13 份回歸文件](../tests/evaluation/disclosure_metrics.json)逐份做輸入消融，包含 1,438 頁，700 頁進入版面分析，272 頁採用 OCR。純原生文字命中 92／364 欄，另加 Docling 命中 364／364 欄，再加 PaddleOCR 亦為 364／364 欄，三者均無額外讀值。未證實 OCR 在這批文字型 PDF 有增益。182 列研究讀值有 B 91、C 91，含四列合併分類只保留為 C 級，當中 132 列可獨立轉為正式欄位和分類，50 列仍有歧義。這是逐列診斷，不能當成完整估計或已可發布的數量。

[同區域比較工具](../src/au_ree/table_compare.py)使用本機 CPU、相同 PDF 和 Docling 表框。下表計算和預設 Docling 相同的原始噸位、品位數字對，分母為該區的預設數字對數。只比較三個區域，無法推論整個引擎的準確率。

|替代路徑|Cowalinya 第 1 頁|Cowalinya 第 16 頁|Goschen Central 第 3 頁|
|---|---:|---:|---:|
|Docling 2.159.1 關閉格位配對|1／1|0／4|0／3|
|pdfplumber 0.11.11|1／1|未找到對應表格|無法解析表頭|
|PaddleOCR 3.8.0 PP-TableMagic，PaddleX 3.8.0，PaddlePaddle 3.2.2|1／1|表格結構未能驗證|0／3，額外 3 列皆衝突|

PP-TableMagic 把一個分量欄錯接到 TREO，每個數字在原文都存在。[跨引擎測試](../tests/test_table_engines.py)要求相同區域的分類、噸位與單位能唯一匹配，再檢查品位、基準和含量。三列重播均為 D 級。未變更預設引擎。此路徑只評估已有 Docling 表格區域，無法衡量完全漏表時的補救成效。

### P5.11　南澳目錄

依 [GSSA 公開的 CKAN 介面](https://github.com/GeologicalSurveySouthAustralia/SARIG-Catalogue-CSW)實測 `package_search`。使用四個 SA 試點名稱進行片語搜尋，依 name 排序，每頁 50 筆，直到 next_start 為空。[九頁回應摘要和雜湊](../tests/evaluation/sarig_search.json)可核對回應筆數和分頁連續性。原始 metadata 僅保留於私有快取。

|搜尋詞|命中|標題含完整詞|含礦權欄位|
|---|---:|---:|---:|
|Koppamurra|38|4|25|
|Jacinth-Ambrosia|195|14|83|
|Boland|17|0|9|
|Comet|114|5|46|

按目錄 ID 跨詞去重後有 352 筆，163 筆帶礦權欄位。搜尋命中可能只是背景敘述，未自動配對專案或授予下載權。[Data.SA](https://data.sa.gov.au/data/api/3/action/package_search?q=sarig&rows=100)另返回 8 筆南澳能源與礦業部紀錄，其中 1 筆符合既有礦權 WFS 和 CC BY 4.0 設定。未新增 GIS 覆蓋。CSW GetCapabilities 回傳 HTTP 403，ISO 19115 只測試了離線匯入。

### P5.12　分組及六層評測

[六份新文件](../tests/evaluation/grouped_set.json)共 176 頁，分為 IDA 的 Central Gawler、ADC 的 Goschen Central 與 WA1 的 Luni 三組。[分組器](../src/validation/grouped.py)依發行人、專案 ID、名稱、別名與公告系列取連通群，拒絕重複 PDF，同組多期公告不可拆分。按文件數平衡三組，本次是固定規則測試，沒有訓練或交叉擬合。同礦區鄰近專案仍可能相關。只有 ADC 一份正例，另五份是指定抽取目標的負對照。沒有第二位獨立標註者，WA 和 SA 均缺少本輪獨立正例。

[讀取器及參考指紋](https://github.com/lleeoo0611-stack/AU_REE/commit/25b03354a574459a074487b5941c4243f567920a)於評分前封存。先比對 PDF 和逐頁文字雜湊，再執行全文選頁與抽取。標註不傳給候選產生器。首次評測選了 141 頁，69 頁執行 OCR。表格層採第一個可定位的 Docling 候選列當錨點。結構層以噸位及品位是否在原文同一行定位衡量，未評完整拓撲。以下數字按 TP／FP／FN 表示。沒有標註的層為 null。

|層級|[首次獨立評測](../tests/evaluation/grouped_metrics.json)|[修正後開發回歸](../tests/evaluation/grouped_regression.json)|
|---|---:|---:|
|選頁|1／140／0|1／140／0|
|表格錨點|0／0／1|1／0／0|
|結構行錨點|0／0／3|3／0／0|
|數字、單位及標準值|0／0／6|6／0／0|
|分類與來源位置|0／0／3|3／0／0|
|正式發布|未實測|未實測|

首次結果的欄位召回率為 0%，無輸出故精確率未定義。檢視結果後才修正原礦多層表頭、% of HM、% TREO 和 JORC 分類佐證。重跑命中三列，兩列 B 級、一列 C 級。舊 13 份回歸的欄位命中數未變。以上兩批現都屬開發資料。第六層另有合成交易測試，不能代表真實發布。仍須新發行人正例與獨立驗證。

重播需合法本機權利、Poppler 25.03.0、以 SHA-256 命名的 PDF 和已核實的本機模型。在 [25b0335](https://github.com/lleeoo0611-stack/AU_REE/commit/25b03354a574459a074487b5941c4243f567920a) 用空的 `scope=()` 重現首次結果。下列命令為開發重播。舊 13 份改用 `scope=(--regression)` 和對應文件目錄。已備妥快取可只執行最後一行。

```bash
export PYTHONPATH=src:tests HF_HUB_OFFLINE=1
scope=(--recheck)
run=(tests/evaluation/vertify_disclosures.py --mode live --local-rights-confirmed
     --directory "$PDFS" --cache "$LAYOUT" "${scope[@]}")
"$DOC_PYTHON" "${run[@]}" --stage layout --assets "$ASSETS"
"$OCR_PYTHON" "${run[@]}" --stage ocr --assets "$ASSETS"
python "${run[@]}" --output "$D/metrics.json"
```

### P5.13　全澳研究清冊與保留組

[來源與專案](../config/national_roster.json)記錄 55 個有 URL、雜湊及定位資訊的來源。依 [Geoscience Australia AIMR](https://www.ga.gov.au/aimr2025/commodity-summaries)、州政府目錄、業主專案頁及公開報告核對 59 個候選項目。其中 50 個標為專案、3 個為礦床、6 個為勘探目標，包含礦砂副產物和早期勘探線索。此數字不代表有 50 份合格資源估計。跨州專案只記一個清冊主州，沒有把全案礦量歸給主州。原試點 17 個 UUID、名稱、州別與發行人都保持一致。

|主州／領地|WA|SA|NT|QLD|NSW|VIC|TAS|ACT|合計|
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|候選項目|26|7|9|2|5|9|1|0|59|
|至少一份已連結 PDF|17|6|1|1|1|2|0|0|28|

[保留組](../config/reserved_projects.json)在多來源重播前固定 18 個候選項目的身分指紋，包含 11 個專案。已知同發行人、別名、群組和公司關係不跨組。這是前瞻保留名單，部分發行人未知，共用的政府圖幅與索引只作發現。正式跨專案測試仍須依實際文件、版型與歷史持有人排除洩漏。ACT 缺已確認的專案，WAMEX 入口回覆 403，未驗證全澳礦權或基礎設施覆蓋。

### P5.14　來源去重、文件關聯與目錄驗證

|輸入|驗證及結果|
|---|---|
|既有公告|用原清單及權限檔的 SHA-256、收據、版本與歸檔內容重播 154 筆，保留 1,124 筆引用線索。另以清冊網址和雜湊共同核對 4 處年報引用，連結 West Balranald、Khaleesi 及 Supplejack。|
|[新增 9 份有日期的公告](../tests/evaluation/national_sources.json)|依首面日期、原始網址與既有 PDF 雜湊核對。公司官網 3 份與 InvestorHub 1 份實際串流成功，另 5 份從本地取得。涉及 8 個專案。|
|[文件缺口](../tests/evaluation/national_gaps.csv)|重播後仍為 163 個不同 SHA-256、163 筆來源事件、210 組候選項目與文件的關聯，逐案 CSV 位元組一致。連到 27／50 個專案及 1 個勘探目標。其餘 31 項中，18 項保留、4 項待核對已引用 PDF 的發布資料、9 項缺登錄關聯。|
|[SARIG 逐筆稽核](../tests/evaluation/sarig_links.csv)|[9 頁](../tests/evaluation/sarig_search.json)共 364 次命中，352 個不重複 ID，163 筆有礦權。770 個標記可正規化，另 3 個黏連標記保留原值與原因。對照 [SA 兩份圖層](../tests/evaluation/pilot_layers.json)的 897 個 EL 與 713 個 ML，抽出試點主張的 9 筆，35 份紀錄命中相同編號。|
|北領地 [GEMIS](../tests/evaluation/gemis_search.json)|實際查詢 Nolans Bore，58 筆中 2 筆標題同時含指定名稱與稀土關鍵詞，離線重播相同。其餘 56 筆包含相似名稱的鋰礦報告。只保留線索，不追蹤附件或推算缺漏日期。|

**SARIG 關聯判定。** 使用報告標題、候選專案礦權清單、有效期、持有人、EPSG:7844 多邊形內部相交。搜尋字詞、地圖代理與僅邊界接觸都不足以支持確認。兩次年報觀測夾住報告日且同一對母子公司均可查證時，僅支持研究關聯。有效圖層屬當期快照，不能證明完整歷史權屬。

僅南澳能源與礦業部的 [Koppamurra Scoping Report](https://catalog.sarig.sa.gov.au/api/3/action/package_show?id=mesac1901) 與 [Jacinth-Ambrosia PEPR](https://catalog.sarig.sa.gov.au/api/3/action/package_show?id=mesac2087) 符合條件。其餘 350 筆保留候選和理由。另以官方 `package_show` 逐筆核對兩筆 ID、礦權、持有人、日期、空間、授權及附件清單，均與固定搜尋結果一致。兩筆目錄標示 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)，附件主機經代理回覆 403，重試仍被拒絕，故新增 0 份 SARIG PDF。公開稽核表僅列目錄 ID、彙總值及本系統判定。未公開原始資料與聯絡欄位。

**範圍。** L1 至 L6 只用於文件搜尋，其中 6 項有 L1 標題線索。搜尋命中、引用、持有人和日期核對都不能代替 JORC 內容抽取。未呼叫真實 LLM、發布資源量或執行排名。WAMEX 及通用州政府檔案介面只驗證了離線傳輸契約。重播方式見 [README](../README.md#全澳研究清冊與來源重播)。

#### 公開 GitHub 設計查核與本地測試

|公開案例|採用方法、適用限制與測試|
|---|---|
|[CKAN 重複收錄問題](https://github.com/ckan/ckanext-harvest/issues/377)及[收錄器](https://github.com/ckan/ckanext-harvest/blob/master/ckanext/harvest/harvesters/ckanharvester.py)|跨查詢以目錄 ID 去重並保存每次來源頁指紋。同 ID 內容衝突或同查詢重複時拒絕不完整快照。見 `test_catalogue_replay.py`。|
|[南澳地調局批次下載](https://github.com/GeologicalSurveySouthAustralia/SARIG-Catalogue-CSW/blob/main/sarig_bulk_pdf.py)|依附件 ID 分開處理，重複附件只產生一次請求。保留獨立授權檢查和不可變版本。見 `test_catalogue_resolution.py`。|
|[Dedupe 候選分組](https://github.com/dedupeio/dedupe/blob/main/dedupe/blocking.py)|依州別、完整名稱及礦權索引縮小候選集。共享編號、日期空白或證據衝突不能自動確認。見 `test_catalogue_resolution.py` 與 `test_national_roster.py`。|
|[Scrapy 媒體請求快取](https://github.com/scrapy/scrapy/blob/master/scrapy/pipelines/media.py)|同批相同 URL 共用下載，跨批核對內容雜湊。授權按各來源事件分開，保留組即使換網址也檢查內容。見 `test_national_documents.py`。|
|[DSpace REST 搜尋契約](https://github.com/DSpace/RestContract/blob/2a0f9a4e1726c26b6e79a160e6dc09c82f587e1f/search-endpoint.md)|核對分頁、公開狀態及 item UUID，保留原始出版精度。以 `test_gemis.py` 驗證漏頁、重複項目與同名異礦種，`test_national_evidence.py` 核對公開數量。|

沿用既有 HTTP、SQLite、Pydantic、Shapely 與測試環境，依賴及鎖檔不變。

### P5.15　跨州礦權與基礎設施

[研究快照](../config/regional_sources.json)列出查詢、來源雜湊與 PDF 頁碼。新增的九筆固定回應涵蓋 [WA DMPE／SLIP](https://www.wa.gov.au/organisation/department-of-mines-petroleum-and-exploration)、[QLD Resources](https://spatial-gis.information.qld.gov.au/arcgis/rest/services/Economy/CurrentQldResourceAuthorities/MapServer)、[VIC](https://discover.data.vic.gov.au/)、[Geoscience NSW](https://data.nsw.gov.au/) 和 [NT](https://data.nt.gov.au/)。只取本輪需要的礦權，沿用 [SA 與 Geoscience Australia 等圖層](../tests/evaluation/pilot_layers.json)。查詢日期與授權按原始服務分列，只有研究判定與彙總對外公開。

- 依編號、州別、持有人、起訖日和原文核對 13 個新增專案的 30 筆礦權主張。27 筆符合觀測日，分布於 12 案。Dubbo 的 EL7631 期限衝突，Jupiter 的 E59/2463 持有人名稱不符，Smokebush 的 P59/2822 查無吻合紀錄。部分符合的案件只使用已核對的幾何，不外推完整權益範圍。Nowie 的同一礦權分成兩塊，先聯集再計算。
- 原有 17 個試點及新增 12 案取得可計算距離的位置。沿用 75 個港口、29,706 個鐵路圖徵及 3,147 個電網圖徵。17 案的三類距離和設施 ID 全部與先前觀測一致。23 案有可用投影面積，3 案取場址點，另有 Yangibana、Browns Range、Grass Patch 在 EPSG:9473 投影後失去拓樸有效性。保留原始幾何與距離，面積留空並標記原因。
- TAS 未取得可用的礦權圖層。ABx 年報所列 EL27/2022 與 Deep Leads 相距約 52 公里，未作配對。ACT 仍無已確認的候選。跨州清冊使用主州，觀測距離不能證明設施可用、所有權或全澳涵蓋。

### P5.16　發行人公告與跨專案文件關聯

[九筆輸入](../tests/evaluation/issuer_releases.json)使用 6 個發行人索引快照與既有 ILU 收據。8 份新增 PDF 與 1 份重用文件增加 12 對關聯。再執行時 9 筆全數重用。相同標題的兩份 ARU 年報與一份補充公告分開記錄。VHM 第 111 頁與 TMX 第 83 頁依各列核對礦權。Dubbo 2024 只供歷史觀測，2026 年報有獨立日期與雜湊，沒有回填歷史發布日。

|計數|原基線|本次|
|---|---:|---:|
|不同 PDF／來源事件|163／163|171／171|
|候選項目與 PDF 關聯|210|222|
|至少一份文件的專案|27／50|37／50|
|至少一份文件的候選項目|28／59|38／59|
|引用線索|1,124|1,124|

18 項保留組維持隔離，其中 11 個為專案。可研究的 39 個專案還缺 Olympic Dam 與 Circle Valley，另缺 Copi North 礦床。標題、頁面提及、資源估計與正式發布的判定分開處理。

### P5.17　跨專案檢查與依賴精簡

[逐案缺口表](../tests/evaluation/cross_state_gaps.csv)與[核對數據](../tests/evaluation/research_controls.json)由相同快照產生。重播兩次的私有逐頁紀錄、空間輸出與 CSV 逐位元組相同。排除未連結的 2 份文件，按 SHA-256 去重後，讀取 169 份、7,184 頁。以分類、噸位、TREO 共現為入口。267 頁命中，其中 38 頁有多個名稱，46 頁無唯一已連結名稱。這 84 頁未歸戶。其他 183 頁涉及 16 個專案，其中 14 案也有空間觀測。

|同頁唯一專案的判定|頁數|
|---|---:|
|只有欄位線索|143|
|原文數值可讀，未全數通過含量驗算|26|
|所有讀得的候選列通過質量驗算|8|
|基準或數值衝突|6|

8 頁全部出自 Yangibana，可能重複引述同一估計。跨頁分散或掃描頁可能漏讀，頁面訊號不足以計算獨立準確率或召回率。此輪只用 Poppler 和既有原生讀取器，無真實模型、正式入庫或排名。詳見[重播方式](../README.md#跨州研究重播)。

直接依賴移除 OWSLib、GeoPandas、pandas、pymcdm、Streamlit、Leafmap。NumPy 與 pypdfium2 已在原鎖檔內，按實際匯入宣告。Docling 與 PaddleX 仍間接需要 pandas。鎖定紀錄由 305 降至 215，保留的名稱與版本完全一致。只安裝核心、sources 及 gis，未安裝 GeoPandas 或 pandas 的環境重播出相同空間結果。P5.10 的三頁比較未顯示通用替代效益，保留回歸用途，pdfplumber 與 PP-TableMagic 改為分開選裝。尚未實作的 mcda 和 dashboard 不預裝。

#### 本次公開 GitHub 查核與驗證

- [QGIS ArcGIS 查詢](https://github.com/qgis/QGIS/blob/f86ae5afcddd4ec63abbc4687fa1fbd8f4839a9b/src/core/providers/arcgis/qgsarcgisrestquery.cpp)與 [pyesridump](https://github.com/openaddresses/pyesridump/blob/5653a59e0f08c2b7e49cdb8ce3e09ae60b107ae8/esridump/dumper.py)提供分開查 ID 與圖徵的設計。針對固定範圍比對完整集合，缺頁、重複與截斷均拒絕。WFS 另核對命中及回傳筆數。
- [Shapely STRtree](https://github.com/shapely/shapely/blob/6a6f8c27f3378e39a9e378e279c0c7600ef36c37/src/shapely/strtree.py)只縮小候選集。以澳洲範圍保守界限及 GRS80 重算，與既有搜尋交叉驗證。參考 [QGIS 投影失效案例](https://github.com/qgis/QGIS/issues/55801)分開檢查轉換前後的幾何，未假設相同根因。見[礦權測試](../tests/test_regional_titles.py)與[證據測試](../tests/test_regional_evidence.py)。
- [htmldate](https://github.com/adbar/htmldate/blob/648a8ae3ba96cc8a08df2fdb722c1f0e3060295f/htmldate/core.py)區分發布及修改時間。限可驗證的公告 ID、發布欄位或同一清單項的唯一連結與日期。Weblink 交叉比對發行人、頁數、大小及固定雜湊。無法只靠年份或檔名定日。見[發行人測試](../tests/test_issuer_releases.py)。
- [uv 依賴分組](https://github.com/astral-sh/uv/blob/main/docs/concepts/projects/dependencies.md)用於分開開發工具與選配讀取器。以[架構測試](../tests/test_architecture.py)比對直接匯入、延遲匯入及宣告，另以[跨專案測試](../tests/test_research_audit.py)核對凍結的計數、保留組及輸入雜湊。

### P5.18　逐列證據、跨表歸屬及獨立評測

初次合併時只用合成案例驗證程式。後續經授權的真實報告測量見[讀取器實測](#讀取器實測)，保留歷史快照及原始獨立評測。

|工作|改動與測試重點|
|---|---|
|P5.18.1|[全澳逐列檢查](../src/au_ree/row_audit.py)同時保留快速掃描及進階表格讀取結果。舊的三項關鍵字條件不再排除進階表格。只合併同一位置且一對一的候選。同一文字來源的兩種讀法不構成獨立證明。|
|P5.18.2|分開記錄文件、頁面、可定位的表格及資料列。部分衝突、總計列和拒讀都保留，不把單列通過擴大成整頁完成。|
|P5.18.3|[共用表頭規則](../src/domain/headers.py)在完整欄名內辨識噸位、品位、含量與比例。合成反例涵蓋 Mt 地名、氧化物混合基準、不同單位及缺欄。Codex 只協助撰寫可測的通用規則。|
|P5.18.4|[共用證據分級](../src/extraction/disclosures.py)將可核對且驗算符合的明細列列為 A，完整欄位證明未揭露含量才列為 B。證據不足為 C，衝突為 D。只靠文字掃描無法確認缺欄。INV-01 至 INV-05、INV-11 及原有 2% 規則不放寬。|
|P5.18.5|[專案歸屬](../src/resolution/row_projects.py)比對本列、表名、章節及已核對的續表。不同局部證據指向不同專案時保留衝突。僅同頁提及不能取得 A 或 B，公司名稱不能代替專案。|
|P5.18.6|[分組測試](../tests/test_grouped_evaluation.py)維持六層評測。可於候選集提供 `template_index`，以文件 SHA-256 對應事先固定的版型 SHA-256。須完整涵蓋歷史與新樣本，跨組同版型或間接相連時拒絕。無版型清單的舊試驗只能聲明既有身分分組。|

[逐列測試](../tests/test_row_evidence.py)使用合成表頭、資料列與模擬版面，包含兩張相同表頭、同頁多專案、錯誤單位、快取不符及混合結果。工程回歸不代表新文件的準確率。`row_evidence.json` 只供診斷，所有列均為 `publishable=false`。

[套件比較](../tests/evaluation/vertify_disclosures.py)固定相同的文件、標準答案及版本。`row_changes.layout` 比較原生文字與加入版面，`row_changes.ocr` 比較版面與再加入 OCR。`gained`、`lost` 分別記錄新增及消失的完整正確列。`extra_added`、`extra_removed` 計算新增與減少的錯列或重複列。即使命中總數不變也能看到退步。缺少標註的評測層保持空值。

#### 施作前查核的公開案例

- [Docling 的跨頁表格問題](https://github.com/docling-project/docling/issues/2976)與 [pdfplumber 的缺格處理](https://github.com/jsvine/pdfplumber/blob/stable/pdfplumber/table.py#L421-L450)說明需要保留表頭來源與空格。沿用已有的續表核對，使用合成錯頁與缺格案例檢查，避免把同頁或相鄰頁視為同表。
- [Microsoft GriTS](https://github.com/microsoft/table-transformer/blob/main/src/grits.py#L373)分開衡量結構與內容。[GroupKFold](https://github.com/scikit-learn/scikit-learn/blob/main/sklearn/model_selection/_split.py#L530)隔離相關群組。沿用本專案六層評測及連通分組，沒有安裝這些專案或宣稱取得 GriTS 分數。

### 讀取器實測

#### 標註文件回歸

使用 [13 份開發文件](../tests/evaluation/generalization_set.json)及[6 份已開封文件](../tests/evaluation/grouped_set.json)，兩組 PDF 雜湊無重疊。按[分組評測](../tests/evaluation/vertify_disclosures.py)的命令分開執行 `--regression` 及 `--recheck`，使用不同輸出路徑，均不傳 `--assets` 或 `--diagnostics`。先核對 PDF、Poppler 25.03.0 全文及版面與 OCR 快取的來源指紋。19 份共 1,614 頁，841 頁進入版面分析，341 頁觸發 OCR。21 個有標註列的頁面中有 13 頁觸發 OCR。

|讀取方式|JORC 完整命中|NI 43-101 完整命中|兩組合計|正確且達 A／B 級|全列正確的正例文件|誤報的對照文件|
|---|---:|---:|---:|---:|---:|---:|
|原生文字|35／161|11／24|46／185|0|0／9|0／10|
|文字加 Docling|161／161|24／24|185／185|93|9／9|0／10|
|文字加 Docling 及 PaddleOCR 備援|161／161|24／24|185／185|93|9／9|0／10|

- [評測程式](../tests/evaluation/vertify_disclosures.py)的 `reader_counts` 逐份核對頁、行、分類、噸位及 TREO 品位。數字簽章涵蓋原值、單位及標準化值。相同列依出現次數配對，重複提案不能提高分數。`complete` 只計算有標註正例、無漏失或多報的文件，`alarm` 記錄空白對照出現提案的文件。分母由各文件加總，另可依 `cohort` 分組。
- 三種讀法均無多報列。Docling 找回 139 列，分布於全部 9 份正例文件。OCR 沒有新增、漏失或誤加完整列，逐份的 A／B 級正確列數也未改變。混合讀法取得 93 列 B 級及 92 列 C 級，當中 JORC 8 份為 B 級 81 列、C 級 80 列。B 級需要確認原表未報含量。辨識到噸位和品位仍不足以證實含量、專案歸屬、發布資格或獨立資源量。
- 最大一份文件佔 107／185 列。兩批都曾用於規則開發，未提供完整的版型清單。這些命中數只適用於開發回歸，不能當作未見專案的準確率。先前獨立測試結果維持原值。

#### 實際推論耗時

另取上述 21 個標註頁和每份對照文件第一個有 OCR 快取的頁面，共 31 頁。兩個本機 CPU 引擎各自載入一次，核對模型資產後逐頁實跑，只在記憶體比對內容。分別計時 `DoclingParser.convert` 與 `PaddleReader.read`，不含建構物件、核對答案與讀取快取。首頁單列，後 30 頁採中位數及由小到大排序的第 27 筆為 P90。

|引擎|首頁|其餘頁面中位數|P90|與既有輸出相符|
|---|---:|---:|---:|---|
|Docling 2.159.1，TableFormer ACCURATE|11.77 秒|7.48 秒|32.11 秒|31／31 頁表格的行列、文字及表頭標記|
|PaddleOCR 3.8.0，PaddlePaddle 3.2.2|8.47 秒|6.11 秒|10.42 秒|24／24 頁文字序列，其餘 7 頁無既有 OCR 對照|

計時為共享主機上的單次抽樣，兩個程序有部分時間重疊。樣本刻意包含複雜表格及對照頁，不能外推全庫耗時。既有 OCR 快取可能來自較早的路由，計時對照頁數與本次路由頁數分開報告。建議保留 Docling 主流程與選配 OCR 備援。取得獨立掃描件及缺字案例後，再判斷是否縮減 OCR 觸發條件。

#### 全澳文件的專案涵蓋率

此處衡量有多少專案能找到具來源的研究明細，沒有逐列標準答案。與前述標註集有 10 份重疊，兩批數量不得相加。使用 `cross_state` 的文件索引，透過 `mode=ro&immutable=1` 唯讀連線取得 `current_research`。沿用 `research_sources` 檢查本機權利、日期、雜湊和保留組。文件去重後依序執行 Poppler、`scan` 及 `audit_rows`。未啟動空間計算、記錄座標、呼叫外部模型或寫入資料庫。前後核對文件索引雜湊一致。

- 可研究的 39 個專案有 37 個關聯到文件。原生文字跑完 169 份、7,184 頁，53 份有候選列。14 個專案有歸屬線索，其中 12 個有強於同頁提及的局部證據。A 級 38 列來自 8 份、2 個專案。另有 C 級 430 列、D 級 56 列，合計 524 列。原生方式無法單獨確認表格未揭露含量，故沒有 B 級列。
- 常見原因包括只有快速掃描找到候選 177 列、無法確認欄位是否齊全 176 列、超出明細範圍 150 列及僅同頁提及 144 列。原因可重疊。舊逐頁篩選範圍之外找到 91 列，其中 6 列為 A 級。
- 只對有對應快取的 10 份、620 頁做同文件比較。原生文字取得 5 列 C 級。加入 Docling 後有 12 列 B 級、55 列 C 級及 3 列 D 級。再加入 OCR，各級列數不變。B 級來自另外 2 個專案。
- 用這 10 份的混合結果取代同批文字結果，另外 159 份保留文字結果。至少有一列 A 或 B 級的專案共 **4／39**。不同文件可能重述同一估計，這是部分文件有版面快取時的研究涵蓋，尚未全庫跑過版面模型。以上列數均未用於發布或排序。

#### 執行環境

專案、Ruff、mypy 及 CI 統一使用 Python 3.12.x。移除 3.11 測試工作與僅適用該版本的六筆鎖檔版本紀錄。Linux 3.12 的全部選配與開發依賴共 205 個名稱及版本逐一比對相同。Docling 與 PaddleOCR 各自使用 3.12 虛擬環境。調整前後的比較基準為 [原始讀取器](https://github.com/lleeoo0611-stack/AU_REE/commit/b7d37ca7503f82f4d3e376c96532992b459184e0)和本次分支，兩批逐份的原有指標與各讀取方式差異統計一致。

參考 [uv 的 Python 版本範圍討論](https://github.com/astral-sh/uv/issues/7429)與 [setup-uv 的版本參數](https://github.com/astral-sh/setup-uv/blob/v6/action.yml)，明定 3.12 系列並允許修補版本更新。[Docling 合併表頭案例](https://github.com/docling-project/docling/issues/5686)顯示單看欄位命中可能掩蓋錯列，因此同步檢查完整列、缺列、重複列及對照文件。

### 候選頁與跨專案驗證

**P5.19 的研究涵蓋為 6／39（15.4%），原基準為 4／39（10.3%）。** 增加 2 個專案，沒有流失。新增證據全為 B 級。獨立驗證兩個正例頁都有選中，但 7 列未取得任何完整命中。這次改善了既有索引的研究涵蓋，跨專案抽取仍未通過驗證。

#### 選頁、歸屬及來源

- [文件評測](../src/au_ree/document_audit.py)以唯讀方式讀取關閉的索引，檢查本機權利、文件雜湊、日期與保留名單。50 個專案排除 11 個保留專案，剩餘 39 個中有 37 個連到文件，未連到文件的 2 個仍計入分母。只計 `PROJECT`，不合計礦床或探勘目標。所有 18 筆保留身分均未抽取。
- [候選頁](../src/extraction/layout_quality.py)先檢查全文的分類列、橫排列、品位、噸位、圖表標題及續表線索。文字讀取仍涵蓋每一頁。單純空白頁、沒有可辨文字線索的掃描表有漏選風險。選到前後兩頁也須另驗證續表關係。
- [逐頁版面](../src/extraction/document_layout.py)核對檔案和頁碼。新頁面以本機 Docling TableFormer ACCURATE 解析。單獨的低評等、圖片或其他表格未解開，不足以在精選模式啟動 OCR。掃描、亂碼、解析失敗、缺格、單位衝突等仍可觸發。既有完整快取模式保留原有結構性覆核。
- [欄位檢查](../src/extraction/disclosures.py)接受明確的 ore tonnes 和 ore tonnage。空白或只剩單位的欄名下若有數字，禁止用該表證明含量未報。[歸屬檢查](../src/resolution/row_projects.py)比對同列專案欄、表名、章節和已證實的續表。專案欄空白、未識別或有矛盾時不得用表名補上。同業比較和單純同頁提及不能取得 A／B。
- 工程依據包括 [Docling 的選頁問題](https://github.com/docling-project/docling/issues/1758)、[跨頁表格問題](https://github.com/docling-project/docling/issues/2976)、[OCRmyPDF 選擇性 OCR](https://github.com/ocrmypdf/OCRmyPDF/blob/main/src/ocrmypdf/_pipeline.py)及 [scikit-learn 分組討論](https://github.com/scikit-learn/scikit-learn/issues/13621)。上述設計分別以來源錯置、續表邊界、無關圖像和身分重疊測試核對，未新增依賴。

#### 同一索引的配對實測

169 份文件共 7,184 頁。10 份已有完整快取，固定以新版重播得到 B 級 5 列、C 級 62 列、D 級 3 列。其餘 **159 份共 6,564 頁**，原本廣篩會選 2,311 頁。本次選到 84 份文件的 152 頁，全部完成版面解析。另 75 份維持原生文字讀取，其中 7 份仍有候選列。沒有把未選頁當成已驗證的空白頁。

下表列數僅計這 159 份文件，最右欄合併既有 10 份後按專案去重。所有組別共用同版本的歸屬和證據規則。實際對 148 個候選頁執行本機 PaddleOCR，限制組只採用其中 91 頁，沿用相同辨識結果。

|159 份文件的處理方式|A 列|B 列|C 列|D 列|合併後 A／B 專案|
|---|---:|---:|---:|---:|---:|
|僅原生文字|38|0|425|56|4／39|
|原生文字加 Docling|50|14|546|90|6／39|
|再加較寬的 OCR，148 頁|50|14|554|106|6／39|
|再加限縮的 OCR，91 頁|50|14|561|99|6／39|

- 限縮後少用 57 頁 OCR（38.5%）。三組有 Docling 的結果逐列核對文件、頁行、分類、專案、歸屬方式、原始噸位及品位、單位、含量和等級，64 列 A／B 明細一致。OCR 可增加旁證，未增加可用專案。較寬的 OCR 另見 7 個分類衝突，均在明細範圍外，限縮後這些列為 C 級。不可由涵蓋率相同推論兩者能查出一樣多的問題。
- 合併後 17 份文件有 A／B 級明細。A 級 50 列來自 2 個專案，原報含量通過驗算。B 級 19 列來自 4 個專案，原表可確認未報含量。新增的兩案分別來自 2 份和 4 份文件。原生文字的 3 列 A 降為 C，其中兩列僅同頁提及，一列超出明細範圍。不同文件可能重述同一項估計，禁止累加或解讀成可發布數量。
- 另有 C 級 623 列、D 級 102 列。C 級中 282 列標為明細，118 列欄位清單不完整，94 列只有同頁專案線索，原因可重疊。這一批沒有全量標準答案，無法由此推算準確率。
- 執行方式見 [README](../README.md#逐列證據與套件評估)。實測沿用兩個 3.12 模型環境，以記憶體和本機程序管線將來源綁定的版面及 OCR 結果交給同一個 `measure`。同一份輸入另做讀取方式對照。索引檔前後 SHA-256 一致。未保存新文件原文、座標、辨識框或版面快取，未執行 GIS、LLM、正式發布或排名。

#### 開發回歸與獨立試驗

19 份已用於開發的文件共 1,614 頁，其中 10 份與上述索引重疊。精選讀取使用 48 頁 Docling 及 16 頁 OCR，涵蓋 21／21 個標註頁，185 列全數命中，無多報。以相同規則重播完整快取為 841 頁及 252 頁 OCR，完整命中數相同。兩者皆為 B 級 86 列、C 級 99 列。舊版 7 列 B 因無欄名的數字降為 C。曾依回歸漏選補強橫排分類，這組不作獨立泛化證據。

[獨立試驗清單](../tests/evaluation/reader_trial.json)先在本機固定三個發行來源、文件摘要和正負例範圍。固定讀取器後才對照內容，先封存目標列簽章再讀取模型結果。資料來自 [American Rare Earths](https://www.americanree.com/projects/halleck-creek/)、[Aclara](https://www.aclara-re.com/news)與 [PLS](https://www.pls.com/)。文件與索引無重疊，另檢查歷史評測與研究清冊的身分、公司、家族和別名。正例只核對各報告第一張符合條件的當期資源表中的分類列、分類小計與總計，排除舊期與單純地質分區。負例檢查整份文件。

|獨立來源|總頁數|選頁／OCR|目標頁|定位列|完整命中|
|---|---:|---:|---|---:|---:|
|美國 JORC|248|7／5|命中|5／5|0／5|
|巴西 NI 43-101|12|3／2|命中|0／2|0／2|
|西澳鋰礦對照|224|0／0|無目標|不適用|0 個誤報|

美國報告已定位 5 列，但表格語境與含量表頭仍有歧義。另有 4 列位於未標註範圍，不評正誤。巴西報告同頁並列現期和前期，版面讀到表格後仍未能把分層的氧化物總品位綁定到 TREO。加上 OCR 沒有改變兩組命中數。不可直接把所有 Total REO 視為相同量測基準。

[重播程式](../tests/evaluation/vertify_reader_trial.py)以完整文件與 Poppler 摘要確認輸入，選頁和抽取結束後才核對簽章。完整命中要求頁、行、分類、兩個欄位的原值、單位及正規化值全部匹配。未對全文件計算精確率。這是一次小樣本、單次標註的外部試驗，沒有澳洲稀土正例或完整的版型隔離，未經獨立複標。開封後僅供回歸，後續調整須換新組別檢驗。僅在獲准的本機環境將各 PDF 以其 SHA-256 命名並準備相符資產，重播命令如下。

```bash
PYTHONPATH=src:tests python -m evaluation.vertify_reader_trial \
  --mode live --local-rights-confirmed --directory "$PDF_DIR" --assets "$ASSETS" --ocr
```

### 分析基準與澳洲跨專案試驗

**P5.20 的分析基準防錯通過合成測試，跨專案泛化仍未達標。** 先以 [P5.19](https://github.com/lleeoo0611-stack/AU_REE/commit/3ad5e6887cb2e71992255b4973ff7de87a00a69d) 為比較基準，將[新版讀取器](https://github.com/lleeoo0611-stack/AU_REE/commit/8ab1b91d3b52c4f16dc1feb123d23e6e8ae00800)推至分支後，才開啟新的澳洲評測文件。後續只調整評測、合成測試與說明，未用這批文件調整抽取規則。

#### 規則與驗證範圍

|任務|行為|驗收依據|
|---|---|---|
|P5.20.1 分析基準|[基準判讀](../src/domain/basis.py)分開記錄樣品、分析方法及測得部分。普通 TREO 未明示方法時保留 `UNSPECIFIED`，不推定已全消解。溶出、交換態、鹽類萃取、部分消解、回收量和互相矛盾的說明不得當作全礦總品位。|INV-01、02、04，含量吻合或未報含量都不能消除基準衝突。|
|P5.20.2 多層表頭|[欄位規則](../src/domain/headers.py)合看上層用途、分析物、分母及單位。品位和氧化物含量分開。模糊的 Total REO 需有同表明確定義，不能捨棄不利的父表頭。|交換欄序、質量與濃度混用、分率、排除項、註腳和多重單位反例。|
|P5.20.3 表格用途|[表格語境](../src/extraction/table_context.py)辨認稀土資源表及字母表號。儲量、探勘目標、同業比較及敏感度情境優先排除。|保留分類、小計、合併分類及總計的區分，不用總計增加明細。|
|P5.20.4 期間|[表格重建](../src/extraction/table_grid.py)並排時只配同期間內唯一的噸位與品位。歷史、無法確定為當期的列和未獨立驗清含量欄的並排資料只供診斷。|INV-05、06，缺一側欄位時不得向其他期間借值。|
|P5.20.5 歸屬|[歸屬判斷](../src/resolution/row_projects.py)辨認字母表號、續表和新章節邊界，沿用上頁表頭時保留其標題與註腳。|同表續頁正例與表號不同、途中切換專案、頁內多表反例。|
|P5.20.6 共用防線|原生掃描、文字欄帶、Docling、OCR、模型回填與發布重查共用分析基準檢查。OCR 可提供反證。研究等級不授予發布權。|INV-10、11，[合成讀取測試](../tests/test_resource_basis.py)及[批次發布隔離測試](../tests/test_batch_pipeline.py)均在斷網環境執行。|

施作前查閱 [Docling 續表分裂](https://github.com/docling-project/docling/issues/2976)與[跨頁合併](https://github.com/docling-project/docling/issues/2060)，以表號和局部上下文限制續接，不靠模型自行合表。參考 [Pint 的無量綱單位討論](https://github.com/hgrecco/pint/issues/2417)保留百分比的分母，參考 [scikit-learn 的群組切分討論](https://github.com/scikit-learn/scikit-learn/issues/13621)以發行人、專案和家族分組。這些案例提供設計參考，沒有引入新套件或把上游討論當作礦業判定標準。

#### P5.20.7 獨立澳洲試驗

[試驗清單](../tests/evaluation/australian_reader_trial.json)在讀取內容前先固定發行人、專案、來源摘要和評分範圍。原始檔摘要不符即拒用，重取後三份均與預先登記一致。依首張當期專案分類資源表核對，先固定可定位列的簽章和影像表的列數，再執行模型。未將位置或答案傳給選頁器。另比對 169 份索引、公用評測歷史、公司、別名及家族。沒有完整的版型隔離或第二位獨立標註者。

|組別|文件頁數|Docling／OCR 頁數|目標選頁|結果|
|---|---:|---:|---|---|
|昆州稀土正例|17|1／0|命中|讀到表格，帶額外成分的品位不能直接當作普通 TREO。原位完整命中 0／5。|
|新州稀土正例|40|5／5|漏選|表格嵌在文字充足的頁內。影像中有 10 列具分類、噸位與品位，缺少文字層行號，未產出目標讀值。|
|新州非稀土對照|22|0／0|不適用|全文檢查未出現誤報。|

- 同批 79 頁新舊讀取器均選中 1／2 個正例頁。新版有無 OCR 的可核對完整列皆為 TP 0、FP 0、FN 5，召回率 0%，沒有可定義的精確率。對照文件誤報 0／1，無法估計母體誤報率。正例中沒標註的行不當負例。
- 影像表由本機工具 Tesseract 以不同解析度交叉查看列結構，未把 OCR 讀值當標準答案。只計列數和頁面是否命中，不計入逐值精確率或召回率。固定結果後，另指定兩個目標頁診斷。兩頁強制 OCR 都出現 `AMBIGUOUS_OCR_HEADER`，影像表亦出現 `EMPTY_GRID`。診斷不回填正式試驗。
- 本次開啟保留組中的 Narraburra 身分。清冊與原保留指紋維持不變，該案及關聯發行來源往後僅作回歸。其餘 17 個保留身分未開啟。兩個獨立正例均未加入全澳研究涵蓋率的分母。

#### P5.20.8 同條件比較

|測量範圍|先前|本次|解讀|
|---|---|---|---|
|合成基準反例|原生文字誤升 11／22，結構表誤升 18／22|兩者各 0／22|11 種非總量描述各搭配有、無含量。模型回填允許數亦由 18 降為 0。兩種全消解正例保留原等級。|
|全澳研究索引|6／39 案|6／39 案（15.4%）|169 份、7,184 頁。A 50 列來自 2 案，B 19 列來自 4 案，C 623 列，D 102 列。未新增或流失 A／B 級專案，無全量標註可估準確率。|
|19 份開發回歸|完整命中 185／185|完整命中 185／185，無多報|精選 48 頁、OCR 16 頁，與完整快取重播結果一致。B 86 降至 82，C 99 增至 103。逐列配對確認 4 列均因 `PERIOD` 降級。|
|前次已開封的跨國試驗|完整命中 0／7|完整命中 4／7|標註範圍 TP 4、FP 1、FN 3，精確率 80%，召回率 57.1%。另有 11 列未標註，對照文件誤報 0／1。|

前次試驗的美國案例中，僅更換分類即可讓剩餘一列的數值與單位簽章吻合。系統判為合併分類，原標註為小計，仍算一個多報和一個漏報。巴西案例定位到兩列，但比較期間和氧化物定義未能消歧。這組改進只代表回歸成效。

全澳測量以相同輸入比較兩版。10 份沿用已驗證快取，159 份重跑全文和 152 個候選頁的 Docling，按需呼叫 91 頁本機 PaddleOCR。合計版面 516 頁、OCR 208 頁，版面失敗 0 頁。兩版共用相同頁面證據。索引唯讀且前後 SHA-256 相同。未記錄新座標、寫入資料庫或將文件傳給外部服務。沒有執行 GIS、真實 LLM、正式發布或排名。

[重播工具](../tests/evaluation/vertify_reader_trial.py)要求本機權利、對應文件與凍結讀取器。沿用上節命令加 `--australian` 重播澳洲組，或加 `--opened-regression` 使用這次的讀取器重播前次組。無參數切換的原試驗需在原版讀取器執行。只有具原始行號的簽章才核對數值，新組另綁定分析物。測試以 [test_selective_layout.py](../tests/test_selective_layout.py)檢查來源隔離、重複計數、影像列與零分母。

### 表格級語義抽取與原值回讀

P6.1 至 P6.3 的新入口與逐列管線並存。只輸出研究候選，不授予 A／B 級、發布資格或 MCDA 用途。既有 `batch`、`extract` 與發布驗證器維持原流程。

**比較基準**　[基準清單](../tests/evaluation/semantic_baseline.json)鎖定舊版提交、既有回歸檔及私有診斷的指紋。39 案中有 6 案取得 A／B 級證據。開發組曾命中 185／185 列，已開封的澳洲組曾命中 0／5 列，另 10 列影像沒有逐值答案。以上均為歷史結果。

```bash
PYTHONPATH=src uv run --offline --frozen python tests/evaluation/vertify_semantic_baseline.py --split tests/fixtures/extraction/semantic_split.json
uv run --offline --frozen pytest -q tests/test_semantic_baseline.py tests/test_table_evidence.py tests/test_semantic_mapping.py tests/test_semantic_cli.py
```

分組檔分為 `history`、`trial`。沿用 [分組檢查](../src/validation/grouped.py)，隔離公司、專案、別名、文件與報告系列。重刊同一估計須沿用相同的 `estimate_versions` 識別碼。隨附分組只含合成資料。真正獨立的實測必須另備未參與開發的報告，先鎖定分組再看結果。

可另以 `--case-review` 比對私有逐案清單指紋，或以 `--compare 舊診斷 新診斷` 比對同一批次的 `project-audit/1`。計數分開列出新增、保留、流失。只有提供獨立標註的負例專案 ID 陣列 `--negatives` 時才統計誤收，缺標註回傳 null。模型候選不可當作此診斷的驗證結果。

**證據與模型**　[輸入契約](../src/extraction/table_evidence.py)使用既有 Docling 版面與續表關係，不預先要求命中特定品位或噸位表頭。儲存格的列欄跨度採零起算、右端不含。證據 ID 只在同一 `source_id` 內有效。文件、表頭、註腳、原值或上下文變更都會改變指紋。模型不接收座標、清冊答案或舊管線的欄位判定。

[語義契約](../src/extraction/semantic.py)要求整組表格只提出一次映射。模型引用儲存格與上下文，Python 按表頭來源、欄位路徑、單位和列清單回讀原值。無法確定時可棄答。OCR 文字只提供上下文，純影像沒有可定位的格位時不得補造數字。即使所有 ID 有效，模型仍可能誤解同單位欄、分類或品位分母。`NOT_REPORTED` 仍是模型提議，須經後續獨立驗證。

**離線操作**　使用已授權且已建立研究關聯的封閉索引，以及相同文件的既有解析快取。第一行只列出表格指紋與頁碼。第二行依指紋讀取 `$FIXTURES/tables/$SOURCE_ID.json`，缺少回放即停止。兩行都不建立資料庫或寫入研究結果。

```bash
./au-ree semantic --root "$ROOT" --run "$RUN" --occurrence-id "$OCCURRENCE"
./au-ree semantic --root "$ROOT" --run "$RUN" --occurrence-id "$OCCURRENCE" --source-id "$SOURCE_ID" --fixtures "$FIXTURES"
```

命令列只顯示狀態、數量與版本指紋。Python 端的 `Provider.table` 在記憶體保留候選、原值及來源 ID。外部模式需另行授權、明確指定單表和 live，並通過來源權限檢查。合成回放及替身測試無法證明真實模型的準確率、涵蓋率或成本。

#### P6.4 共用驗證

執行上述單表命令時，[驗證器](../src/resolution/semantic_validation.py)會重新從同一輸入指紋回讀原格，並以原件的 pypdf 文字獨立核對。輸出只含統計與原因碼。

- `readings` 是能回讀的值數。即使格位與單位都有效，仍需檢查完整表頭、氧化物、品位分母、測量基準、類別、時期、截止條件、專案清冊與文件關聯。當資源量表題明列 TREO 加 Sc₂O₃ 的 ppm 截止條件，且兩者各有唯一的獨立品位欄時，該條件只用於篩選。其他定義與註腳仍可否決，不得反推是否含鈧。
- `validation.rows` 含非明細列。原生文字須能唯一定位表頭與整列，並按順序還原同一表區。遇到分行、同列重複、影像無文字或證據衝突時保守隔離。此要求可能漏掉真實的跨頁或多層表格。各項 `issues` 可重疊，不可相加作為失敗列數。
- 預設 `NOT_CHECKED` 不換算、不驗算。僅在另有運算授權或使用合成資料時才可於單表命令加上 `--check-mass`。此時沿用 INV-01 至 INV-04 的 Decimal 換算與成分檢查，含量相對誤差上限 2% 含端點。欄位清查及原文支持未揭露才記 `NOT_REPORTED`，不以推算值補缺。分開查看 `validation.mass` 中的 `PASS` 和 `NOT_REPORTED`。
- `checked_rows` 僅計通過上述檢查的明細。這個數字不能替代 A／B 級、版本選擇、獨立發布或 MCDA 可比性。模型棄答不計成功，無效回覆另記 `REJECTED` 與安全原因碼。缺回放、來源異動或未授權仍停止。

#### P6.5 同表對照

[比較器](../src/extraction/semantic_comparison.py)以 `source_id` 和同列「噸位格、總品位格」的有序配對計數。同一個數字出現在另一欄不算相同。CLI 的 `comparison` 比較本次程式的逐列規則與表格模型，分為雙方一致、只在逐列、只在模型。舊規則的結果不當標準答案。沒有獨立標註時兩邊分數均為 null。明確標成無正例的表才可當負例。只在可定義的分母上報分數。

本機回歸以已核對指紋的既有逐案紀錄選八案，各取已診斷的第一個代表文件頁，固定整頁全部表區，保留原先選頁漏失與同頁其他專案。以同一份 Docling 2.159.1 版面，分別執行 `fda0f3e` 逐列讀取、更新後逐列讀取與原有表格語義契約。比較範圍限於原格指認，包含可能的彙總列。未重建完整版本、未驗算真實資源量、未寫庫。八案已用於診斷，不能作為新公司盲測。

受限文件只在離線程序內使用。試驗用本機 Qwen2.5-1.5B-Instruct GGUF（權重 SHA-256 開頭 `6a1a2eb6d156`）、llama-cpp-python 0.3.38、ChatML、溫度 0、種子 11、16,384 詞元視窗，為指令預留 400，輸出上限 1,600。固定表格提示並要求只回傳含來源識別碼的 TablePlan JSON，依結構限制輸出，單表最多一次，不重試。這是本機研究實驗，沒有新增部署依賴或改動預設供應商。

**回歸結果**　以程式提交 `43dd98c` 核對 8 份文件、8 頁、16 個表區。7 頁在既有原生或影像候選清單內，另 1 頁直接指定。這項測試不能用於估計選頁召回率。

| 檢查 | 結果 |
|---|---|
| 逐列規則的原格指認 | 舊版 14 對全部保留，更新後 17 對。新增 2 對明細及 1 對總計，均來自同一表區。總計不得加回明細。另 1 列仍缺證據。 |
| 模型前置條件 | 1 個表區沒有資料格，1 個超出視窗。其餘 14 個各呼叫 1 次。 |
| 表格模型 | 7 次輸出截斷、4 次引文不受引用內容支持、3 次證據 ID 不存在。0 次通過完整回讀。呼叫累計約 2,045 秒，計 59,448 個輸入與輸出詞元，未使用外部 API。 |
| 研究涵蓋 | 8 案的既有診斷均無本案 A／B 級。同頁他案的 3 列 A 級不列入。這次沒有產生新增 A／B 級證據。完整 39 案與獨立未見組未重測，沿用歷史紀錄。 |

**決策**　保留逐列讀取器。先解決輸出過長、無效引用與無法定位原格的問題，再以同一比較邊界重測。未通過回讀的候選不進入數學驗算。上述數字只適用於這一組本機模型、解碼設定和診斷頁。

#### P6.6 限定證據選項的本機回歸

`semantic --compact` 為選用模式。每張表建立八欄封閉契約。模型只能回傳來源指紋前綴、表別、標題及專案段落代號、三個欄位代號與分析基準。代號只在當表有效。允許明示未知，含量未揭露另有獨立選項。Python 重查指紋、角色清單、重複鍵與重複指派，還原完整來源 ID、多層表頭、單位及原格，沿用獨立回讀和證據驗證。無單位或單位不明的欄位不開放選擇。清冊只用來核對已指認的原文。未解決的日期、截止條件與情境保持未知。

合成重播沿用原命令並加 `--compact`，夾具另存於 `$FIXTURES/compact/$SOURCE_ID.json`。原契約和逐列對照仍可使用。獨立的本機腳本需有授權、已快取版面、通過兩段 SHA-256 檢查的本機權重及備妥 llama-cpp-python 的研究環境。只輸出統計，未開啟含量驗算。此處的 `--live` 只啟動本機推論，與一般供應商的連線模式分開。

```bash
PYTHONPATH=src:tests python tests/evaluation/vertify_compact.py --live \
  --root "$ROOT" --run "$RUN" --weights "$WEIGHTS" --digest "$DIGEST" --source-id "$SOURCE_ID"
```

沿用 P6.5 同八份文件的八個診斷頁，核對 Docling 的表區及資料格數。兩輪共用記憶體中的 16 個表區、相同來源 ID 及逐列對照。Qwen2.5-7B-Instruct Q4_K_M、llama-cpp-python 0.3.38、ChatML、種子 11、溫度 0、視窗 16,384、輸出上限 160，以每表 JSON Schema 限制解碼。每輪各略過一個沒有資料格的表區，其餘各呼叫一次。第二輪依首輪發現加入既有單位及質量欄位角色限制，屬同組修正後重測。

| 同頁回歸 | 呼叫 | 截斷／不存在的 ID | 回讀成功表區 | 原格對／與逐列相同 | 總詞元 | 累計推論秒數 |
|---|---:|---:|---:|---:|---:|---:|
| P6.5 歷史 1.5B | 14 | 7／3 | 0 | 0／0 | 59,448 | 2,044.76 |
| 7B 首輪 | 15 | 0／0 | 2 | 6／5 | 5,978 | 325.24 |
| 7B 限制欄位角色後 | 15 | 0／0 | 5 | 14／8 | 5,960 | 338.25 |

第二輪 5 個表區可回讀，另 6 個未提出映射、2 個重複指派同一質量欄、1 個數值格衝突、1 個沒有可映射的列。後四類均不採用。共 4 個診斷頁有原格對，含彙總及可能屬他案的資料。逐列規則的 17 對中，8 對相同、9 對只有逐列提出，另有 6 對只有模型提出。兩輪回讀後皆無通過全部非算術檢查的列。原文表頭與行文、表格範圍、欄位清單、專案及分析基準仍有衝突。未新增 A／B 專案，未計算真實資源量、寫庫或發送文件至外部。

這是已知失敗樣本的工程回歸。歷史與本次同時變更模型、輸入及輸出契約，推論時數受硬體負載影響。格對一致數不是正確率，未做未見專案或全體重測。保留原流程及驗證門檻。

#### P6.7 原文定位與語義回歸

六案的歷史對照先用原生文字及 Docling 重建原文行指紋，再和已鎖定的歷史紀錄取交集。指紋包含文件雜湊、頁碼、行號、原文行與兩個表頭。原生文字單獨重現 9／17 筆，加入版面後重現 17／17 筆，涵蓋 6／6 案。這項檢查只驗證原文仍可定位，不會授予舊等級、替模型選格或證明新版已恢復六案的研究資格。

另以 P6.6 相同本機模型、解碼設定、短提示與逐列對照，逐表核對來源指紋後重跑。以下每組均為已知診斷頁。回讀對包含彙總和同頁他案。末欄只計專案吻合、屬明細且所有非算術檢查都沒有衝突的列。前期試用較長提示的四次完成呼叫及一次中止不列入正式比較。

| 對照組 | 表區／呼叫 | 詞元／推論秒數 | 可回讀表區（舊→新） | 原格對（舊→新） | 與逐列相同（舊→新） | 本案無衝突明細（舊→新） |
|---|---:|---:|---:|---:|---:|---:|
| 歷史六案 | 6／6 | 2,602／179.57 | 4→5 | 53→57 | 3→11 | 0→3（1 案） |
| 同八個難案 | 16／15 | 6,113／363.19 | 5→4 | 14→10 | 8→8 | 0→0 |

八案中有一表無資料格，七表未提出映射，兩表重複指派欄位，一表數值格衝突，一表無可映射列，四表可回讀。其中六對屬他案，只有兩列符合本案歸屬及明細條件，均仍有表格範圍與分析基準衝突。回讀減少的四對來自一個原先也未通過驗證的表區。沒有證據顯示八案的可信產出提升。

保留逐列對照及原始格位。八欄契約沿用既有證據 ID，另由 Python 綁定唯一的副欄位，核對多層單位、表前引言或明示專案欄。分開報告整表連續性、表頭、行與格位衝突。FAST 僅供結構異常頁對照，兩頁分別仍缺資料格及存在跨度衝突，修復 0／2。沒有自動替換版面。沒有計算真實含量、寫入資料庫、重新分級或執行未見組評測。

本機重播沿用上節命令，可加 `--project-id "$PROJECT"` 限定計數。下列獨立模式需要同一份本機授權及已備妥的 Docling 權重。FAST 另驗證相同版本的 fast 設定及權重雜湊。歷史檔須符合鎖定的快照及校驗碼。

```bash
PYTHONPATH=src:tests python tests/evaluation/vertify_compact.py --live \
  --root "$ROOT" --digest "$DIGEST" --assets "$ASSETS" --anchor-page "$PAGE" \
  --reference "$REFERENCE" --project-id "$PROJECT"
PYTHONPATH=src:tests python tests/evaluation/vertify_compact.py --live \
  --root "$ROOT" --digest "$DIGEST" --assets "$ASSETS" --compare-page "$PAGE"
```

#### P7.1–P7.4 文件證據與欄位驗證

**架構盤點**　以 `3cd15f0` 為起點。靜態直接匯入由 125 個模組、567 條相依關係，變為 129 個模組、588 條相依關係。模組及套件層均未檢出循環。此檢查不涵蓋執行期任意動態載入。

| 路徑 | 處置與邊界 |
|---|---|
| 原生逐列、Docling、既有完整與 compact 契約 | 保留為比較基準。沿用原始表格 ID、合成測試及鎖定快照。新路徑不使用舊路徑的答案篩選欄位。 |
| 文件與表格 | 共用 DocumentInput 與 TableInput。每份文件判讀一次，每個邏輯表格各一次。版面保留跨頁來源、儲存格跨度與原文段落。 |
| 語義與驗證 | 將所有非空表頭路徑交給模型，一欄只能有一個角色，未知用 OTHER。文件提示不能代替表內專案與標題證據。沿用單位、表格連續性、欄位清單、分析基準與質量檢查。 |
| OCR、FAST、PP-TableMagic | 保留既有按需比較用途，未增設自動重試。正式發布、GIS、圖譜及 MCDA 路徑不變。 |
| 本機推論 | 原分散在三個評測腳本的權重載入收斂到 `extraction.local_model`。歷史結果保留成對雜湊驗證，禁止混用新舊模型的結果。 |

本機採用 Mistral AI 官方 Apache 2.0 權重 [8B](https://huggingface.co/mistralai/Ministral-3-8B-Instruct-2512-GGUF/tree/0102285ad796bd99af90f58de616092e5630e970) 與既有小模型評測入口的 [3B](https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512-GGUF/tree/eb599d408350ea2bb60452cb86be7c7b2fc28227)。沿用既有研究環境的 llama-cpp-python 0.3.38（MIT），以 GGUF 內嵌模板與 JSON 文法解碼。因新增 CLI 執行入口，將它列為選用依賴並鎖定間接依賴 diskcache。預設 CI 不安裝模型後端或權重。不變更既有外部服務設定。

| 用途層級 | 最高可作的判讀 |
|---|---|
| L0 | 已取得文件，沒有可評測表區。 |
| L1 | 已定位表格或候選格。未知角色、缺單位、非唯一格位或原文衝突保留原因，不能補零。 |
| L2 | 原始欄位與單位有獨立原文支持。仍可能有歸屬、整列或情境衝突。 |
| L3 | 顯式啟用運算後通過整列、單位與適用的數學檢查。NOT_REPORTED 與 PASS 分列。 |
| L4 | 須另經正式發布、版本與比較條件檢查。本審查器不授予 L4。 |

文件與表格的 level 取最高單欄層級。應搭配 by_concept、unresolved、缺值及整列衝突閱讀，不能當成專案 A／B 等級。INV-01～04、INV-10、INV-11 的測試見 `tests/test_field_evidence.py`，也保留既有整列與負向案例。完整文件提示受本機視窗限制，超長輸入或輸出截斷不得靜默採信。

**合成實測**　以 8B、溫度 0、種子 11、16,384 詞元視窗及 320 詞元輸出上限做開發對照。初版由模型逐一填欄時重複使用同一個品位欄，遭拒絕。改成逐表頭選角色後仍發現漏選與基準混淆。最終以本體代碼重測兩個已知合成版面，兩表均選對礦量與總品位的原格。標準表兩欄停在 L2，含量揭露狀態仍不確定。換欄表英文全稱品位為 L2，陌生礦量名稱缺獨立語義佐證，停在 L1。兩表均未達整列 L3。回放另修正驗證器只接受 TREO 縮寫的問題，仍須核對氧化物定義與單位。未使用真實文件、未測 3B、未進行未見公司評測。

#### P7.8 局部衝突隔離與簡版欄位對照

`semantic --fields --compact` 沿用簡版封閉契約與原有表題 ID。兩階段模式沿用文件提示和表內段落 ID。兩路各自先核對完整回覆及來源，再把有歧義的角色標為未知。多欄同角色、同欄多角色、含量狀態矛盾都保留原因，不任選第一欄或補值。對未受影響的欄位逐一檢查表頭、單位、原生文字與基準。衝突表最多 L2，禁止進行整列運算。舊規則與嚴格解析器仍可獨立比較。未知證據、重複鍵、來源不符仍拒收，合成與 CLI 測試見 `tests/test_field_evidence.py`（INV-01～04、INV-10、INV-11）。

**實測設計**　沿用 `56f3aa3` 的六個歷史正例及八個診斷案。14 份授權報告各取原先固定的一頁，22 張表的輸入指紋全數吻合，17 條歷史來源重現。原規則定位 32 對格位。使用上述官方 8B、種子 11、溫度 0 與相同提示，簡版輸出上限 160 詞元，兩階段每次 320 詞元。兩條路徑分別推論，同一回覆在記憶體中分別接受嚴格與局部檢查。嚴格路徑的逐表狀態均與上輪一致。未再次執行 3B。

| 方法 | 模型呼叫 | 映射衝突表 | 衝突表留有候選 | 衝突表保留 L2 | 全部 L2 | 至少一個 L2 的固定頁面 | 同列礦量及 TREO 均為 L2 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 簡版加欄位核對 | 21 | 1 | 0 | 0 | 13 | 5 | 0 |
| 兩階段加欄位核對 | 33 | 14 | 9 | 21 | 42 | 7 | 5 |

一張表無資料格，另有一張在兩階段路徑缺可選表頭。兩階段實際送出 13 次文件及 20 次表格請求。隔離後保留 141 個 L1 候選與 21 個 L2 欄位（四案），其餘五張衝突表沒有可保留欄位。兩階段 L2 由 21 增至 42，六個歷史正例由 17 增至 18，八個診斷案由 4 增至 24。簡版的 13 個 L2 已包含於兩階段結果，按來源表、列、格位和概念去重，不跨路徑組合新列。

**驗收界線**　L2 計算欄位觀測次數，可能包含彙總列、其他專案及不同情境。兩階段的五對 L2 格位有四對與規則相同，兩條嚴格路徑的目標明細均未通過所有已執行的檢查。這次未執行真實資源量驗算、入庫、正式發布或獨立盲測，不能推算準確率或更新歷史 6／39 涵蓋率。

參考 [Pydantic #7140](https://github.com/pydantic/pydantic/issues/7140) 的部分結果需求、[Pandera #719](https://github.com/unionai-oss/pandera/issues/719) 的多錯誤蒐集與 [Frictionless #1842](https://github.com/frictionlessdata/frictionless-py/issues/1842) 的原始輸入保護。只採用設計原則，不增加依賴。重播相同回應須得到相同判定，衝突不能消失。

#### 逐格引用與表格關係映射對照

`tests/evaluation/table_variants.py` 從同一組合成明細產生有固定亂數種子的直向、分類橫跨欄群和轉置表。獨立保留標準明細及來源格，不從待測程式反推答案。`tests/test_table_relations.py` 交叉測試三種方向、三種單位位置、三種表頭深度與八組排序及干擾條件，共 216 張表。每張驗證原格集合、分區、分類、礦量、品位和單位。另測長表、受損格位、彙總、跨情境、欄位互換與不可信回應。離線測試將正確映射或正確引用交給各自的 Python 路徑，衡量結構能否表達答案。模型自行選擇的成功率需另測。

`extraction.table_relations.describe` 在單一格網內收集每個數值格的列、欄、分類、單位與分區證據。同方向、相同表頭文字路徑與單位共用一個 H 編號。分類需有唯一可讀標籤，合併格依原始跨度展開，空白不自行向下填值。模型只看去重後的標題描述，回傳礦量與 TREO 標題配對。`expand` 在共同分類、分區、上層群組及交點內回讀原格，保留舊有 `Detail` 介面。這條實驗路徑沒有接入正式驗證器或資料庫。未標示的分區可能缺失，合併錯誤的分類可能漏列，且錯誤的標題配對可能波及整組，不能據此自動發布。

參考 [pandas #17676](https://github.com/pandas-dev/pandas/issues/17676) 的成組反透視提案，以同一交點配對相依量值，缺項不補值。[Docling #5686](https://github.com/docling-project/docling/issues/5686) 記錄寬表的合併、分裂和欄位位移，故保留原始格位並以破壞性反例驗證，不把合成格網通過率外推至 PDF。

關係映射共用 `Fragment.semantic_cells()`。完全漏標時只恢復有唯一分類、礦量及 TREO 品位欄，且有同列數值和相容單位支持的單層表頭。參考 [Docling #207](https://github.com/docling-project/docling/issues/207) 與 [#3401](https://github.com/docling-project/docling/issues/3401) 的合併列及配對問題，保留原始格網，將修復放在關係層。呼叫 `describe(table, native_text=layout_text)` 或 `map_relations` 時可附上同頁原生版面文字，只有本機 Python 使用文字。以唯一表頭界定表格後，受損列須符合唯一的礦量與品位組合、完整數值序列及相容的分區。重複配對、無法辨識的表頭位移或不明分區不補值。`Detail.classification` 保留原格，讀取經原文確認的分類用 `Detail.classification_text`，比對依據見 `Detail.native`。

五張固定年報表格由相同格網重播，使用既有 Python 欄位辨識及唯一同軸配對，沒有呼叫 LLM。沿用原格評分器，正確由 13 增至 18 筆，錯配由 2 增至 4 筆，漏配由 9 降至 2 筆，兩次均無多報。另用原生文字列指紋及第二個讀取器核對 4 筆合併分類，分類和全列數值都符合，納入此補充證據可確認 22/24。兩筆分區無法唯一識別，維持未解析。這是已知樣本回歸，未驗證陌生文件或正式發布。離線反例與證據不可變檢查見 `tests/test_table_relations.py`。

**純 Python 表格介面與跨專案重播**

從 [凍結版本 8643560](https://github.com/lleeoo0611-stack/AU_REE/commit/86435604b73c2dda47490b3c188efd34bbc705eb) 使用下列介面。輸入是單一 Docling 格網與同頁 Poppler 版面文字。原生文字僅供本機對齊，無須載入推論模型。

```python
from extraction.table_relations import extract_python

result = extract_python(table, native_text=layout_text)
for detail in result.details:
    category = detail.classification_text
    original = result.source.index()[detail.classification.id]
    witness = result.native_lines[detail.native.line_hash] if detail.native else None
```

沿用原實驗的表頭路徑搜尋與 `research_column()`，只展開唯一同軸礦量與 TREO 組合。`source` 保存原格，`view.links` 指向表頭證據，`view.headers` 記錄單位。`roles`、`pairs` 與 `error` 保留無唯一配對及空輸出原因。未改變正式驗證或發布規則。

參考 [Table Transformer](https://github.com/microsoft/table-transformer#evaluation-metrics) 分開驗收表格發現及結構辨識，並參考 [Docling 多層寬表](https://github.com/docling-project/docling/issues/5686)、[合併文字](https://github.com/docling-project/docling/issues/4189) 和 [pdfplumber 重疊欄](https://github.com/jsvine/pdfplumber/issues/912) 的原格限制。保留原格及獨立文字證據，以實際明細和欄位命中計分，未引入其他引擎。

本次凍結 src、config、pyproject.toml 和 uv.lock，前後核對雜湊。每份正例文件指定一張目標表。全文採既有 `priority_pages` 篩選所有頁面，再對選中頁面的所有格網執行相同函式。抽取不讀目標頁碼、專案或答案。另以原文明細及第二個讀取器核對，原格配對要求分類、分區及原數字格相符，單位另計。A 組沿用原評分器及四筆合併分類的獨立補充核對。全文計分將指定表外的輸出全列入預測分母，包含合理的其他分項及跨頁重刊。此精確率衡量單一目標表的篩選能力，未判定其他表中的每筆數值有誤。

|組別|文件|原格正確|含補證正確|指定表輸出|表外輸出|指定表完整|全文含補證 P／R／F1|
|---|---:|---:|---:|---:|---:|---:|---|
|A 既有回歸|5|18/24|22/24|22|28|4/5|44.0%／91.7%／59.5%|
|B 已知專案新年度|4|14/20|18/20|18|13|3/4|58.1%／90.0%／70.6%|
|C 未參與本輪開發|9|12/44|12/44|13|6|3/9|63.2%／27.3%／38.1%|
|另測歷史清單未見專案|4|5/23|5/23|5|19|2/4|20.8%／21.7%／21.3%|

A 組五個格網指紋吻合，指定表無多報。B 組 16 列與 A 分類、原值及單位相同，剔除後剩 3/4 正確。C 組有五份文件曾受測，三份其他文件含歷史重刊，另有一案曾以不同文件受測。另測四案為後續補樣，含多截止情境及報告明確定義的 REO 等義表頭，另有一份只列個別氧化物的負對照，輸出零筆。未據結果調整抽取規則。

跨專案兩批合計 13 案，篩選 841 頁中的 24 頁，13 張目標表均進入候選。指定表內正確 17/67、回傳 18 筆，P／R／F1 為 94.4%／25.4%／40.0%。全文回傳 43 筆，P／R／F1 為 39.5%／25.4%／30.9%。逐案平均召回率 45.9%，兩路徑平均 F1 分別為 47.1% 和 35.9%。首個阻礙為表頭或單位 42 筆及分類或分區 8 筆。樣本跨地區且不等權，不能外推全澳。只在記憶體處理真實文件，無模型呼叫、資源量計算或資料庫寫入。詳表留在本機。

**局部關係映射與多情境抽取**

本段的 A／B／C 改指三個程式版本。沿用上段 9＋4 案作開發評估，另以相同五份年報回歸。重新核對 18 份 PDF 的 SHA-256，三版共用同批 Docling 格網、原生文字、選頁與舊答案。先抽取再由原評分器核對，單位按該筆證據配對另計。原格分數仍要求分類、分區及原數字格，年報的補證分開列示。歷史重刊及所有失敗案例都保留。既有候選清單未找到可確認未曝光的新增樣本。

|程式版本|指定表正確|錯配／漏配／多報|精確率|召回率|F1|整表完整|表外輸出|全文精確率／F1|
|---|---:|---:|---:|---:|---:|---:|---:|---:|
|A [PR #31](https://github.com/lleeoo0611-stack/AU_REE/pull/31)|17/67|1／49／0|94.4%|25.4%|40.0%|5/13|25|39.5%／30.9%|
|B [局部唯一配對](https://github.com/lleeoo0611-stack/AU_REE/commit/5a5dd10ae397edb0a1f8d2d0e2b74578499d7473)|17/67|1／49／0|94.4%|25.4%|40.0%|5/13|25|39.5%／30.9%|
|C [再加入表頭、單位及情境證據](https://github.com/lleeoo0611-stack/AU_REE/commit/cafc82aba33ae0876295860e246555942ccd0128)|42/67|1／24／0|97.7%|62.7%|76.4%|8/13|32|56.0%／59.2%|

三版均在 841 頁中選出 24 頁並涵蓋 13 張目標表。C 版的 43 筆指定表輸出皆通過兩個單位的核對，保留原 17 筆正確及 1 筆分區錯配。逐案平均召回率從 45.9% 升至 74.1%。全文分母包含其他分項與重刊，C 為 42/75。五份年報三版均為原格 18/24、含補證 22/24、完整 4/5、指定表多報 0。未呼叫模型、計算資源量或寫入資料庫。

B 版確認局部隔離可用，這批真實樣本沒有單靠解除全表限制增加命中。C 新增的 25 筆分布在 4 案，包含上層成本與欄位尺度分離 3 筆、獨立單位列 7 筆、帶數字註腳的品位及多截止情境 15 筆。後者集中於一張表，不能歸因於單一單位規則。開發中曾因未標記的重複表頭沿用舊欄名而多報 3 筆，改以重現的分類標頭和新欄名證據重設區段。剩餘 25 筆未通過，首個阻礙為表頭／尺度 15 筆及分類／分區 10 筆。仍須另取未曝光文件檢驗泛化。

呼叫 `extract_python` 後用 `zip(result.details, result.matches, strict=True)` 逐筆取得明細與兩條來源連結。從 `link.scope.context` 讀分區及列情境，從 `link.evidence` 讀原表頭路徑，從 `result.view.headers[link.header].unit` 讀單位。不同情境各自保留，不合計。`pairs` 僅列局部候選，含歧義項，不能套回全表。研究用的表頭恢復須顯式啟用，正式發布路徑沿用原設定。

借鑑 [Table Transformer 的父層包含條件](https://github.com/microsoft/table-transformer/blob/main/src/postprocess.py#L666)、[pandas 多層索引展開](https://github.com/pandas-dev/pandas/blob/main/pandas/core/reshape/reshape.py#L452)、[Docling 重複表頭](https://github.com/docling-project/docling/pull/5672)和[分區漏標](https://github.com/docling-project/docling/issues/3164)、[pdfplumber 合併格](https://github.com/jsvine/pdfplumber/issues/420)。PDF 未提供 Word 的重複表頭旗標，須核對格網中的正向證據。空白不代表延續。沿用 `tests/test_table_relations.py` 的 216 張變形表另驗純 Python 輸出及原格 ID，追加同值異區、衝突隔離、父層干擾、單位列、重複表頭與跨表反例。

#### 表格上下文、證據關聯與多層分區

本機開發評估沿用 [PR #32](https://github.com/lleeoo0611-stack/AU_REE/pull/32) 的文件、標準答案與原格／原文補證計分。以文件雜湊核對來源，先抽取後評分。18 份文件只解析一次，四組共用相同的選頁、原文和記憶體格網。B 與 C 各自從 A 測量，C 只套用分區改動。13 案共 841 頁，24 頁入選，13 張指定表皆找到。下表列指定表成績，全文精確率另計指定表外的輸出。

|版本|正確|錯配／漏配／多報|精確率|召回率|F1|完整表|全文精確率|
|---|---:|---:|---:|---:|---:|---:|---:|
|A 原始基準 `4a22b2a`|42/67|1／24／0|97.7%|62.7%|76.4%|8/13|56.0%|
|B 上下文與單位 `6dd6886`|43/67|1／23／0|97.7%|64.2%|77.5%|8/13|56.6%|
|C 分區與分類範圍|44/67|0／23／0|100%|65.7%|79.3%|9/13|57.9%|
|D 整合 `955896e`|45/67|0／22／0|100%|67.2%|80.4%|9/13|58.4%|

- B 加回 1 筆。以表內首末列唯一對應到的緊鄰註腳核對氧化物定義，保留原始欄名、尺度與定義證據。曾因混用截止條件和品位定義錯拒 6 筆，已區分兩者並重播。表內缺倍率時不由數值推測。
- C 加回 2 筆。命名分區需有跨度、相異子分類與自身總計列。多個分區欄保留原始層級，重複表頭、情境切換與總計阻斷分類延續。有具名小計的共用分類或原文可定位的共用分區僅進入 `PythonExtraction.contextual`，保留原格與結束證據。原錯配 1 筆因此改列漏配，沒有算成新增正確。
- D 保留 A 的 42 筆原有正例，45 筆指定表輸出的兩項單位皆相符。仍缺尺度 12 筆、缺分類或分區的原格跨度 8 筆、表頭與分類殘片混合 2 筆。8 筆上下文候選另行對照相符，沒有覆蓋該列的原格，均不計分。全文另有 32 筆表外輸出，精確率為 45/77。未達 80% 召回率與 10/13 完整表目標。
- 五份年報四組皆為原格 18/24、含補證 22/24、完整 4/5，指定表多報 0。未找到額外未曝光且已授權的合格文件。這是重播結果，無法推論對未見專案的準確度。全程模型呼叫 0，未進行資源量計算或寫入資料庫。
- 公開實作參考 [Docling 表註連結](https://github.com/docling-project/docling/pull/6212)及[分區漏標](https://github.com/docling-project/docling/issues/3164)、[Table Transformer 父子跨度](https://github.com/microsoft/table-transformer/blob/main/src/postprocess.py#L666)、[pandas 同父層表頭](https://github.com/pandas-dev/pandas/blob/main/pandas/io/excel/_util.py#L238)與[非連續表頭回歸](https://github.com/pandas-dev/pandas/pull/72216)、[pdfplumber 合併格](https://github.com/jsvine/pdfplumber/issues/420)。PDF 缺少 JATS 的明示表註關係，空白也無法證明從屬。沿用 `tests/test_table_relations.py` 的 216 張變形表，另驗註腳衝突、同頁異表、單位來源、重複分區、合併分類及錯誤跨度。

#### 凍結版系統資格驗證

**CONDITIONAL GO**。允許離線產生候選、核對原文及重播。正式採信需要專案、估算版本與可發布證據，這條研究路徑未提供完整銜接。

- 基準為 PR #33 合併提交 `ad91dede0ae999ba83e423b1db53acf203862c9c`。事前固定程式、設定、依賴、口徑及分組，結果出來後未修正抽取或驗證。前後比對 `src`、`config`、`tests`、`pyproject.toml`、`uv.lock` 與評分來源相同。
- CPython 3.12.14、uv 0.13.9、Docling 2.159.1、docling-core 2.110.0、docling-parse 7.29.1、Poppler 25.03.0、PDFium Python 5.15.2。Linux x86-64，4 vCPU、16 GiB，每個解析程序一個運算執行緒。鎖檔 SHA-256 為 `2773a108b0d47237933725b3491043dc79edc80fb3f0ff725f3c0d2aa0840dd8`。
- 先比對 PDF 雜湊、專案、礦區、基準日線索、相同分類及原印數值與單位、歷次曝光。年度不同不保證估算不同，日期不明時不以年報年份填入。A、B、C 全部已曝光，維持原先逐列評分。D 先以 Poppler 及 PDFium 對照原文並固定答案，再執行待測程式。單人雙讀取器核對，無第二位標註者。文件、答案與逐筆評分僅限本機。
- 原格命中須滿足既有分類、分區與兩個數值格條件。允許唯一原文補證的成績另列，單位另核。全文模式把目標表外輸出也計入分母。表外列未逐列判定內容真偽。無輸出表保留在目標分母，專案宏平均將無輸出的精確率計為 0。專案整組重抽，不拆散同表明細。

|集合|原格|含補證|指定表 P / R / F1|完整表|全文 P|判定|
|---|---:|---:|---|---:|---:|---|
|A 開發 13 案|45/67|45/67|100% / 67.2% / 80.4%|9/13|45/77|PASS 基準重播|
|B 年報回歸|18/24|22/24|100% / 91.7% / 95.7%|4/5|22/50|PASS|
|C 已知專案跨年|14/20|18/20|100% / 90.0% / 94.7%|3/4|18/31|PARTIAL|
|D 獨立首見|1/1|1/1|100% / 100% / 100%|1/1|1/1|NOT VERIFIED|

- A、B、C 從 1,691 頁自動選出 46 頁，22 張目標表均可找到。這是有事先目標的正例覆蓋率，無完整陰性標註可估計文件篩選精確率。A 的 22 筆漏配分成 12 筆尺度揭露不足、8 筆缺跨列分類或分區原格、2 筆表頭與分類殘片混合。8 筆只列為上下文候選。B、C 各缺 2 筆。同一分區標籤在兩年都被拆成兩格，分類仍在，兩列均未建立配對。C 的 20 筆有 16 筆與 B 同專案逐列組合相同，包含兩份目標全同的報告。A 有一張目標表零輸出，32 筆表外輸出使全文精確率降至 58.4%。
- D 在 25 個年報網址中有 14 個取得失敗、2 份舊文件、7 份無法獨立確認目標表。其餘 2 份屬同一澳洲專案，同一估算共揭露 3 次。首次 1/1，另兩處重刊只做診斷。未達事前要求的 5 個未曝光專案，精確率 95% 的研究門檻為 **NOT VERIFIED**。

```text
本機重播    PDF → 原生文字 → priority_pages → Docling → bind → document_input
            → extract_python → 原格明細或 contextual → 本機核對
正式批次    manifest → Registry → resolve → parse → NativeIndex → discover
            → Recipe / Job → Provider / Workflow → publish_verified → Repository → NetworkX
```

- `extract_python` 未接入正式批次，證據等級及專案版本自動歸屬為 NOT INTEGRATED。清冊仍需公司、基準日、情境、資源領域及氧化物基準。正式交易只用合成資料與暫存庫驗證。136 個模組、644 條靜態匯入關係，未發現多模組循環。格網角色、研究欄位及發布核對有功能交疊，不能直接互換。
- 24 份 PDF 每份三個新程序重解析，再由三個新程序共用首輪記憶體格網，每次重新讀原生文字及選頁。六輪 24/24 文件的選頁、原文、表格、格網、配對、引用、結構化輸出、錯誤和計分一致。按首輪計，含重刊與表外列共 161/161 筆可追溯，A/B/C 含補證命中的 85 筆單位都正確。不包含未接入的分級或估算版本。真實文件未送模型、未寫庫、未換算資源量。
- 合成故障十種，涵蓋損壞、空白、無表、逾時、缺欄、單位不相容、重複表、模組錯誤、原文矛盾及缺版面快取。錯件 10/10 隔離，誤入庫 0，同批有效件 10/10 通過。相同初始登錄的新庫正序、反序及中間插入壞件皆相同，23 個節點、29 條關聯。中斷後重跑跳過已完成文件。合格重刊留兩版、只選一版。單帶快照缺起始登錄時，整批在開始前拋出 `KeyError`。單件隔離不涵蓋整批前置條件。工程整體 **PARTIAL**。
- A/B/C 每種模式各 22 份 × 3 次，單份服務時間平均／中位／P95 分別為重解析 76.89／59.91／211.49 秒、快取 0.99／0.80／2.13 秒。Docling 平均 76.04 秒，主程序最高 RSS 1,421 MiB。快取 138/138 頁命中。計時排除下載、計分及發版，P95 取最近上秩。快取由本機測量工具提供。主要重解析三程序共享主機，獨立樣本另測，不能當作服務吞吐量或正式壓力測試。
- 既有 pytest 1,534 項含 216 張變形表。另以本機最小量測腳本複用 `test_batch_pipeline`、`test_geopackage` 夾具及 SDK 替身，15 項通過。GitHub CI 可重跑專案套件，未包含外部受限標註、本機解析資產與臨時量測。
- 方法參考 [OmniDocBench](https://github.com/opendatalab/OmniDocBench) 的分段與端到端計分、[Table Transformer](https://github.com/microsoft/table-transformer/blob/main/src/grits.py) 的結構與內容分離、[scikit-learn](https://github.com/scikit-learn/scikit-learn/blob/main/sklearn/model_selection/_split.py) 的分群隔離、[Hypothesis](https://github.com/HypothesisWorks/hypothesis/blob/master/hypothesis/src/hypothesis/extra/ghostwriter.py) 的冪等性及 [Airflow](https://github.com/apache/airflow/blob/main/airflow-core/tests/unit/models/test_taskinstance.py) 的重試狀態觀測。沿用專案口徑，未加入外部框架。

#### 研究抽取與專案涵蓋率

沿用 `ad91ded` 的抽取器和 `3a288ff` 的資格邊界。在 `national audit-tables --python-coverage` 內銜接，保留原本逐列驗算路徑。只採計有權限、未保留、已連結且通過來源檢查的公告。固定使用試點清冊的全部專案作為分母。

1. 從 `Registry.research_snapshot` 取得當前公告，保留公告 ID、原文件 SHA-256、日期與專案候選集合。清冊中的發行人僅供追溯。跨專案文件可重複出現在各專案的文件、未解格網與歸屬未明計數，不能相加當成不同文件或明細。
2. 逐頁驗證檔案來源、頁號、資產、Docling 系列版本、解析設定及內容校驗碼。記憶體快取以格網來源指紋複核。未選頁、缺頁、解析失敗、無唯一配對及局部證據衝突各自留痕。只有具有明確表格歸屬的資源表才計入專案，即使無法展開明細也能記錄表格。
3. 將 `extract_python` 的 `details` 和 `matches` 逐筆嚴格對齊。從原格查回表頭、單位、分類與兩個數值指標，原生文字另以行指紋核對。對於抽取器提供的表後原生註腳，轉接層核對同頁原行與註腳指紋，另存為 `native_notes`，不虛構格位。`contextual` 僅列候選。透過既有 `assign_project` 核對表內線索與文件連結，僅整頁提及或候選衝突均隔離。以 `Row` 及既有分級記錄未驗算或矛盾，直接格位不等於 A／B 級。無真實含量計算、寫庫或發布資格。
4. 礦床僅接受明示礦床欄。估算有效日期須有局部日期依據，不能晚於來源發布日。版本比對沿用原格單位，保留證據位置與情境，細節見下方「跨文件估算識別」。
5. 欄位矩陣在專案層顯示各自的最強證據。`DIRECT_EVIDENCE` 與 `CONTEXTUAL_EVIDENCE` 分開。清冊階段或成因最多只作背景。未整合欄位列 `NOT_IMPLEMENTED`，缺檔、歧義與抽取失敗分別列 `SOURCE_MISSING`、`AMBIGUOUS` 和 `EXTRACTION_FAILED`。沒有獨立缺項核對，不宣稱 `NOT_REPORTED`。原值、原文、座標與私有清冊結果不入庫、不上傳。

工程參考採用 [Docling 的逐件轉換狀態](https://github.com/docling-project/docling/blob/main/docling/document_converter.py)與[混合成功及失敗案例](https://github.com/docling-project/docling/issues/5727)、[LlamaIndex 的來源與處理雜湊](https://github.com/run-llama/llama_index/blob/main/llama-index-core/llama_index/core/ingestion/pipeline.py)、[Splink 候選集限制](https://github.com/moj-analytical-services/splink/blob/master/splink/internals/blocking.py)及 [OpenLineage 版本分離](https://github.com/OpenLineage/OpenLineage/blob/main/spec/facets/DatasetVersionDatasetFacet.json)。來源雜湊只能確認文件內容一致，候選集合也不能單獨證明歸屬。沿用既有權限與證據檢查，未引入框架或外部服務。

`tests/test_research_coverage.py` 以合成文件檢查多事件去重、同公司不同專案、同文件多估算、不同礦床與截止條件、重刊及版本衝突、原文補證、上下文分流、空索引保留完整分母、損壞快取、故障隔離、三輪一致及禁止寫入。私有 PDF 回放與 CI 分開，研究涵蓋率不表示抽取準確率或新專案泛化成績。

##### 跨文件估算識別

`national audit-tables --python-coverage` 在原有資料流中，以 `relation_audit` 連接 `resolution.estimate_identity`，再由 `research_coverage` 對各專案的直接證據執行 `resolution.estimate_linkage`。只回傳研究關係，不建立正式 EstimateSet。

| 身分或指紋 | 用途及邊界 |
| --- | --- |
| SHA-256、document_id、occurrence_id | 相同 PDF 保留多個事件，依最早發布日排序。只取註冊簿當前修訂，`revisions` 保留原事件指標。公告引用日期與發布日期均不能補估算日期。 |
| candidate_id、anchor_id、resource_candidate | 由文件與原始位置追溯表頭、單位、格位及原生文字證據。保留原始表題於來源內，輸出只帶位置及指紋。 |
| scope_id、estimate_candidate | 文件內區段與候選 UUID。跨方法或補證前後以不變的證據 ID 對照各次輸出的 `memberships`，保留舊快照。唯讀模式不維護可變歷史庫。 |
| estimate_identity | 需直接明細、唯一專案、明示礦床、有效日、資源量類型及可用測量基準。以範圍和已知情境限定，分類屬於明細。相同基礎身分下仍可有不同截止條件。 |
| scenario、version | 以已知情境、測量基準與截止條件識別情境。基礎身分及明確截止值、單位、基準共同產生研究版本鍵。衝突鍵保留供核對，排除於 `version_ids`。 |
| literal_signature | 比對同一分類及彙總層級、同尺度原印明細。消除數字排印差異，保留正負與倍率。跨量級換算只以合成資料測試既有 INV-01。 |

1. 日期沿用既有日期解析，限明示有效日。消除表號、已確認的專案別名、型別與已解析條件的呈現差異。保留地質、化學符號及其餘情境限定詞的指紋。未辨識的措辭仍可能拆分身分，不能將所有摘要字面差異解讀成地質差異。
2. 在專案內依已知礦床、有效日、明細、已知截止情境、同文件及註冊引用產生候選。空值不進索引。引用僅增加候選。`DISTINCT_ESTIMATE` 與 `DISTINCT_SCENARIO` 分流明示差異。證據不足時保留 `POSSIBLE_MATCH` 或 `UNRESOLVED`，不推遞合併。
3. 完整身分一致且重疊明細相容時可列 `SAME_ESTIMATE`。跨文件、發布日較晚且所見明細集合連同重複次數完全一致才列 `REPRINT`。同分類同尺度的矛盾隔離為 `CONFLICT`，同版其他配對也停止計入。僅缺列不判衝突。不同尺度無授權換算時不能確認重刊。每個後續範圍只計一次重刊，保留每一組來源比較。候選重刊不等於版本確認。
4. `unresolved_scopes` 計未能識別基礎身分的來源區段，`unresolved_versions` 計未達完整研究版本的來源區段。兩者均不代表有多少份不同的未知估算。`direct` 保留證據筆數，`distinct_details` 僅針對無衝突完整版本的明細指紋去重。未執行正式發布核驗。

驗收以 `tests/test_estimate_identity.py` 及 `tests/test_research_coverage.py` 為準。舊方法把原始標題放入情境鍵，先重現表號、日期格式與跨表題衝突三項失敗。測試涵蓋重排、單位、化學符號、不同範圍、缺值、部分重刊、修訂、衝突隔離與重跑。私有對照沿用同一文件、格網及明細，固定核對樣本後才比較。舊方法沒有獨立的基礎身分指標，兩版均另報原完整條件。新增身分計數不代表取得新文件。未見公司泛化仍為 `GENERALIZATION_NOT_VERIFIED`。

借鑑 [Splink 候選分組](https://github.com/moj-analytical-services/splink/blob/master/splink/internals/blocking.py)、[Record Linkage 索引](https://github.com/J535D165/recordlinkage/blob/master/recordlinkage/index.py)及 [Dedupe 分組鍵](https://github.com/dedupeio/dedupe/blob/main/dedupe/blocking.py)限制比較範圍。[OpenRefine 指紋討論](https://github.com/OpenRefine/OpenRefine/issues/3200)說明文字正規化可能丟失資訊，故保留化學與數學差異。[OpenLineage 版本欄位](https://github.com/OpenLineage/OpenLineage/blob/main/spec/facets/DatasetVersionDatasetFacet.json)啟發來源與版本分離。[pandas 合併測試](https://github.com/pandas-dev/pandas/blob/main/pandas/tests/reshape/merge/test_merge.py)及[空值合併討論](https://github.com/pandas-dev/pandas/pull/69784)用於檢查重複鍵與空值風險。這些技術無法取代來源證據，沒有引入外部比對框架。


準備既有核可 8B 模型後，從專案根目錄執行下列獨立命令。三組使用相同的四張合成表與來源指紋，無需 PDF。每行 JSON 只包含指紋、計數、例外和成本。逾限與拒答保留在目標分母。正確須符合原格，明確區名可由前序分區標題繼承。未命中數為目標減正確，不正確輸出數為回傳減正確，兩者可能包含同一筆錯配。耗時涵蓋每次模型請求，排除載入與 Python 處理。

```bash
PYTHONPATH=src:tests python -m evaluation.vertify_table_relations --live --model-dir "$MODEL_DIR" --arm pointers
PYTHONPATH=src:tests python -m evaluation.vertify_table_relations --live --model-dir "$MODEL_DIR" --arm relations
PYTHONPATH=src:tests python -m evaluation.vertify_table_relations --live --model-dir "$MODEL_DIR" --arm explicit
```

加入 `--negative` 可對相同的直向及轉置表執行缺欄反例。數值保持原樣，目標品位換成單項氧化物，正確行為是零回傳。兩張反例分開計分。正例各跑一次，合成四表的實測如下。

| 路徑 | 直向 | 轉置 | 橫向欄群 | 長表 | 輸入／輸出 tokens | 模型秒數 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 逐格引用 | 3/3 | 3/3 | 6/6 | 18/18 | 4,043／1,336 | 725.9 |
| 關係簡版 | 0/3 | 0/3 | 0/6 | 0/18 | 535／28 | 48.7 |
| 關係明示 | 3/3 | 0/3 | 0/6 | 18/18 | 771／47 | 72.4 |

簡版四次皆回傳空陣列。後續以相同格網及契約追加明示提示，列出輸入定義及 JSON 範例，仍允許不配對。明示組為探索性對照，未做獨立驗收。轉置與橫向欄群恰好同時包含干擾欄。長表佔 18/30 筆，須同時看單表結果。這些數字不代表真實文件準確率。

缺欄反例中，逐格組與明示組在直向表各誤報 3 筆，在轉置表均無回傳。簡版兩張反例均無回傳，但正例也全部漏配。使用 `--arm explicit --blank-distractor` 另測兩張未命中的表，保持格網、目標與提示不變，只清空 NdPr 標題和對應數值。轉置回到 3/3，橫向欄群回到 6/6。干擾消除同時改變候選數及 H 編號，無法單獨歸因於 NdPr 名稱。兩項補充實驗均未混入主比較。保留逐格引用作為對照，兩條路徑都不能以候選命中取代獨立驗證。

#### 表格優先實驗

單表逐格引用實驗使用 `extraction.cell_pointers.plan_table(table, model)` 預覽容量與分段，`map_table(table, model)` 才呼叫已載入的本機模型。輸入限單一原始格網的 `TableInput`，輸出為四個來源格的引用，分區格可空。僅供研究對照，既有 CLI、驗證器及發布條件維持原狀。每格由 `normalize_cell` 另建原文、值文字、單位、已知尾註與型別。只有候選篩選使用拆分資訊，未做換算。單位或註腳無法辨認時不推測數值。

容量按模型分詞器、上下文、實際訊息與可能的數值對數估算。預留聊天模板空間，以最長格號的完整四鍵 JSON 估算逐筆輸出。640 tokens 為空間足夠時的小表預留量。選用的同表原生摘要僅在整表放得下時附加，超出時先嘗試移除摘要。仍超出才沿自然分區切分，必要時切在完整列群之間，重複表頭、單位與區名，保留原格號。單一列群超限、缺少候選、越段引用、相互矛盾的格位或回應截斷時整表回報失敗。模型正常結束仍可能漏列，分段覆蓋率不等同抽取正確率。

參考 [Docling Core #722](https://github.com/docling-project/docling-core/issues/722) 的多層表頭資訊遺失案例，直接保留原格、跨度與標記。參考 [llama.cpp #30750](https://github.com/ggml-org/llama.cpp/issues/30750) 的列舉約束問題，Python 再檢查每段各角色的允許格號。合成測試 `tests/test_cell_pointers.py` 對照 INV-01、INV-10、INV-11 的原單位、缺值與證據保留要求，涵蓋六種格式、錯誤格式、橫向分類、長表合併與截斷。未變更正式驗收門檻。

`semantic --fields --table-first C` 分兩次要求本機模型判讀同一張表。表題與欄位路徑保留合併表頭的分組。列標籤保留順序與是否有數值的標記，省略獨立數值格。模型可引用同一片段中緊鄰、明確標示並橫跨全表的分類標題。引用與原文不符會觸發 `ROW_SCOPE_CONFLICT`。Python 在回覆後回讀原格與原生文字。多組重複概念若有各自獨立的上層表頭，`header_groups` 僅列出同組內可唯一配對的候選。正式驗證仍隔離多義欄，禁止任選一組或跨情境配對。

D 組用 `--table-first D`。先做 C 組檢查，僅在表別、表題、專案或品位基準缺失時提供一次本表小節、段落與註腳。表題完全沒有清冊名稱可視為缺少歸屬。已指向其他專案時不得改選。補讀回覆只允許填入指定的缺項，改變後重跑同一驗證。兩組都禁止外部模型、資源量運算與入庫，原本的結構化及簡版讀取器維持可用。

參考 [Docling #5686](https://github.com/docling-project/docling/issues/5686) 對寬表合併表頭錯位的報告，以及 [Unstructured #2990](https://github.com/Unstructured-IO/unstructured/issues/2990) 對表格獨立分段的討論。實作只使用既有來源格位與階段指紋，無法恢復解析時遺失的欄位。合成測試 `tests/test_table_first.py` 涵蓋 INV-01～04、INV-10、INV-11 的來源綁定、分組、錯列、重複原文、缺格、補讀與離線隔離。

日常實驗按要驗證的問題選擇少量案例，用 `--source-id` 固定表格。報告需列出樣本數、選擇理由與同樣本基準。僅在需要重新估計整體成效時擴大實測，保留完整離線回歸。各組數字只適用於實際測量範圍。

本機對照使用相同的 Ministral 3 8B Instruct 2512 Q4_K_M 與驗證器。原定 14 案的版面指紋均已核對，依使用者指示縮小推論範圍。僅統計歷史六案和兩個重點診斷案各一頁一表，未完成的下一案不列入分母。A、B 使用相同八表的歷史紀錄。C 和 D 共用相同請求及回覆指紋，D 另有七次局部補讀。下表將共用成本分別計入各組，秒數只含推論。

| 八案流程 | 呼叫 | token | 秒 | L2 欄位 | 同列配對 | 無衝突目標明細 |
|---|---:|---:|---:|---:|---:|---:|
| A 舊兩階段 | 16 | 16,012 | 1,069.6 | 23 | 5 | 0 |
| B 完整表格 | 16 | 30,790 | 2,794.3 | 23 | 5 | 0 |
| C 表頭及列標籤 | 16 | 6,563 | 694.2 | 11 | 0 | 0 |
| D 按需補讀 | 23 | 11,572 | 1,073.4 | 11 | 0 | 0 |

兩組均達到節省一半 token 的目標，但所有 L2 欄位均為礦量。兩組各有一表因上層分類引用衝突被拒，其餘七表有局部衝突。D 補回一個目標名稱匹配，未增加有效配對。結果不支持替換預設流程。未核算資源量、未寫入研究資料庫、未更新研究涵蓋率。

#### 結構化文本優先的欄位驗證

`semantic --fields` 使用 `fields/2` 表格請求。文件和表格先綁定不可變的來源，表格請求再綁定文件指紋、表格指紋與文件提示。模型看到完整的原始格位矩陣及局部證據，按實體欄與非空本文列選擇角色。拒絕缺列、額外欄位、數值輸出及過期映射。Python 在回覆後才執行原格回讀、原生文字核對與領域規則，不代填模型未選的附屬欄位。前版 `fields/1` 僅供明示對照，P7.9 的歷史重播仍使用原契約。簡版、逐列批次與正式發布門檻維持原狀。

參考 [Docling #5686](https://github.com/docling-project/docling/issues/5686) 的寬表合併欄風險及 [LangExtract #565](https://github.com/google/langextract/issues/565) 的空值定位問題。保留解析器提供的合併範圍與空格，缺格不補值。這無法復原解析器已遺失的文字。整表輸入也可能超出本機模型視窗，未完整回覆不採用。

`tests/test_field_evidence.py` 以合成跨頁表、無數值群組標題、遺漏成分、分類錯誤與過期回覆核對 INV-01～04、INV-10、INV-11。另用模擬模型檢查執行順序與無寫入限制。欄位有依據但分類被拒時，`supported_pairs` 仍可為正，`clear_detail_pairs` 必須為零。此輪未執行真實推論或重算研究涵蓋率。

#### P7.9 正確欄位映射對照

固定 `0859f4f` 的解析、契約、欄位驗證和列驗證。測試只替換欄位與表題、專案證據的選擇。保留既有分類、整表回讀和範圍限制，故結果代表這條管線在已核對樣本的通過情況，不能推論整體準確率或驗證器理論上限。

- `src/au_ree/validator_oracle.py` 以來源指紋、專案 UUID 與本表證據 ID 綁定參考映射。檢查預期分類、原格及目標專案。角色分開報告未辨識、明確不符和重複欄位，沿用既有拒收條件。支援獨立的簡版與兩階段回覆重播。舊規則只產生格位對，故其對照沿用參考映射中的其他條件，並限於原規則選中的列。
- `tests/test_validator_oracle.py` 涵蓋 INV-01～04、INV-10、INV-11 相關的來源、口徑、範圍與拒收對照。用同一合成表逐一改變條件。相鄰表新增含量文字會使原表觸發含量矛盾，移植數字與重複來源仍會被拒絕。分類僅見於表題、無數值的總計標題，分別可令組表或回讀失敗。實驗不改線上判定。
- 參考 [Docling #3698](https://github.com/docling-project/docling/issues/3698) 的合併儲存格問題與 [#5426](https://github.com/docling-project/docling/issues/5426) 的表身遺失案例。將欄位交點是否完整、是否能建立計畫、是否能回讀及是否通過驗證分開記錄。未引入套件，也未將這些案例的推測成因套用到本批文件。

**固定樣本實測**　14 案各一頁，22 張表的輸入指紋皆與 P7.8 相符。獨立於模型輸出核對原頁的 Poppler 版面文字、表頭、類別和整列數字序列。只取能唯一核對的樣本，未經第二位標註者複核。主測限同列或緊鄰前列顯示分類的原礦明細。分類只在標題出現的多截止情境分開計數。

| 樣本 | 核對列 | 原格完整 | 完成配對回讀 | 嚴格非數學檢查通過 | 同時通過雙欄證據 |
|---|---:|---:|---:|---:|---:|
| 主測 8 案，核對映射 | 24 | 24 | 20 | 3 | 3 |
| 同一主測，規則格位對加固定背景 | 24 | — | 10 | 3 | 3 |
| 另 1 案，分類僅在標題 | 15 | 15 | 0 | 0 | 0 |

主測 4 列在嚴格逐列檢查前停止，17 列在驗證時仍有衝突，3 列通過且集中於同一案。不能把全部失敗歸為錯誤拒絕。其餘 13 張表包含 7 張非目標表、2 張無可核對明細、1 張不同品位基準、2 張橫向多組分類、1 張缺乏本表專案證據。P7.8 只保留統計及指紋，缺少原始模型回覆，兩個真實模型對照臂留空。未重跑模型、未做資源量運算、入庫、重新分級或盲測。保留歷史 6／39 涵蓋率。

**本機重播**　使用已獲授權的本機來源。從標準輸入提供私有 `Reference` JSON，必須先獨立核對，不得由受測讀取器自動生成。欄位為 `source_id`、`target`、`material`、`measurement`、`title` 與 `project` 的本表 P 代號、`ore`、`treo` 和 `contained` 的 H 代號、`details` 的列 ID 到分類對應。僅確認表內無含量欄時可用 `absent`。不在命令列傳入答案。`--live` 限本機授權資料，無網路、模型或發布入口。

```bash
PYTHONPATH=src:tests uv run --offline --frozen python tests/evaluation/vertify_validator_oracle.py \
  --live --root "$ROOT" --digest "$DIGEST" --run "$RUN" < "$PRIVATE_REFERENCE"
```

固定單頁重建用 `--page "$PAGE" --assets "$ASSETS"` 取代 `--run`，需既有 Docling 環境。回放既有私有模型輸出可加 `--compact` 或成對的 `--document` 與 `--table` 檔案。缺少回覆時輸出 null，不補零。參考映射及模型原文不得提交。

### 圖片與跨期表格驗證

P5.21.2 修復新文件的研究讀取器。舊文件快取及已開封樣本保留原狀。這次只用合成資料，未重跑真實文件。6／39 是先前的專案涵蓋率，獨立組 0／5 及另 10 列影像計數仍是歷史紀錄。

| 問題 | 處理與驗收 |
|---|---|
| 正文蓋過圖片表 | 沿用 PDFium，先看圖片占比，只對合適頁面產生短暫灰階縮圖，長邊最多 960 像素。格線、欄間留白或頁面資源表標題可觸發候選。照片、小圖、切片圖、旋轉或低對比圖仍可能誤判。 |
| 缺文字行號 | 記錄 TEXT_LINE、TABLE_CELL 或 IMAGE_TABLE 的邏輯身分。以文件雜湊、頁碼、表格、列欄與內容指紋核對。無文字行號時，單一來源不給 A／B。兩來源須在相同位置、類別、原值、單位及含量揭露上相符，OCR 證據帶內信心至少 0.90。矛盾或定位不唯一保留原因，不產生假行號。 |
| 跨期、缺格與基準 | 僅恢復子欄歸屬唯一的合併期間表頭。同一期的含量須可單獨驗證。歷史列、無從判定的年份及跨期缺欄不提升。獨立保留額外氧化物、重礦物、可浸出等不相容觀測供記憶體內核對。ΣREO 須有明確且唯一的本表等義定義。 |
| 誤歸專案 | 長名稱僅覆蓋同一次提及內的短別名。跨頁礦床連結須有明文關係、相符表題及可核對的段落範圍。分開記錄表格、期間、持分、品位門檻與情境指紋。這些指紋不建立正式 EstimateSet，也不進行加總。 |
| 可重播性 | 預設僅輸出總數。選用私有診斷時納入無文件專案，分清無歸屬和驗證失敗，同一批輸入可逐案比較得失。診斷檔不可覆蓋，不得提交。 |

已在含 Poppler 與 documents 依賴的本機環境檢查五頁合成 PDF，可用下列命令重播。文字規則選中 0 頁，加上圖片預檢後選中 1 張格線圖，4 張對照皆未選中。此實驗只驗選頁。列級測試以合成 Docling 格位及 OCR 詞序驗證配對、竄改、錯值、缺值、歧義及相反線索，未執行真實模型。

```bash
PYTHONPATH=src:tests python tests/test_visual_tables.py
uv run --offline --frozen pytest -q tests/test_visual_tables.py tests/test_table_scope.py tests/test_audit_diagnostics.py
```

新澳洲試驗的設計檔須獨立於既有評測與開發群組。沿用 `preregistration` 和 `frozen_reader()`，在接觸預測前用獨立標註建立正解。若有逐列影像標註，`image_signatures` 以文件雜湊、頁碼、證據類型、表格、邏輯列及欄產生位置鍵，以鍵、分析物、類別、列型及兩項原值與單位的正規化簽章產生答案。演算法見 `image_proposals()`，不得以待測預測產生正解。以 `reference_digest(design)` 填入 `reference_sha256`，另存唯讀副本。摘要能檢查一致性，無法單獨證明事前登記。未標註的影像列只報計數。逐列圖像命中、漏失與多報在 `image_scores` 單列，負例上的任何有效讀值都列為警報。

施作前參考 [Docling Core #996](https://github.com/docling-project/docling-core/issues/996) 的表頭歸屬提案與 [#942](https://github.com/docling-project/docling-core/issues/942) 的跨格案例，保留邏輯欄及來源，不依賴尚未提供的介面。[Docling #5254](https://github.com/docling-project/docling/issues/5254) 提醒逐值比對 OCR，[pdfplumber #685](https://github.com/jsvine/pdfplumber/issues/685) 提供結構分界思路，[pypdf #2790](https://github.com/py-pdf/pypdf/issues/2790) 提醒控制圖片記憶體。此處限制渲染尺寸，未量測解碼尖峰，也未新增依賴。

### 研究重播條件

1. 使用 [README](../README.md) 的 coverage 及 tables 命令，保持輸入和授權檔原位元組。私有目錄中的 PDF 依 SHA-256 尋址。具備原件時才能重做解析。使用 Poppler 25.03.0，coverage 深度 2、上限 220。使用三個獨立帳本、不同 PYTHONHASHSEED，對照報告、矩陣、搜尋佇列及表格結果。帳本內的警示建立時間不做位元組比較。
2. 年度搜尋快取使用 `<公司代碼><年份>.html`。本機發布事件的 metadata 快取則按 release_sources.csv 的 index_sha256 與 metadata_sha256，分別命名為 `<SHA-256>.html`。保留原始內容，不下載同名新檔代替歷史快照。留出原件使用 `<SHA-256>.pdf`。
3. 下面命令各使用新的輸出路徑。只有最後兩次數值核對需要本機 llama-cpp-python 0.3.38、已核實權重及明確的 `--live`。網路只用於取得公開資料，不將原件送至外部模型。預設 pytest 不執行這些命令。

```bash
export PYTHONPATH=src:tests
python tests/evaluation/vertify_document_coverage.py "$D/replay" "$D/second" "$D/index"
python tests/evaluation/vertify_release_sources.py --directory "$D/ledger/raw/pdf" \
  --rights "$D/rights.json" --catalog "$D/catalog.json" --cache "$D/metadata"
python tests/evaluation/vertify_table_transfer.py --pilot-rows "$D/tables/resource_rows.json" \
  --local-rights-confirmed --output "$D/regression.json"
python tests/evaluation/vertify_table_transfer.py --directory "$D/independent" \
  --local-rights-confirmed --output "$D/transfer.json"
python tests/evaluation/vertify_table_readback.py --directory "$D/ledger/raw/pdf" \
  --rights "$D/rights.json" --models data/research/models --live --output "$D/small.json"
python tests/evaluation/vertify_table_readback.py --directory "$D/ledger/raw/pdf" \
  --rights "$D/rights.json" --models data/research/models --live --large --output "$D/large.json"
```

## 正式發布整合與跨專案驗證（2026-12-17）

**工程通過，研究驗收未達標。** [新樣本](../tests/evaluation/jorc_holdout.json)由 8 份可取得的年報中選出 5 份具可核對資源表及 TREO 口徑的 2024 年報，每案一列、兩個欄位。樣本含澳洲 NT、NSW、TAS，以及馬拉威、巴西。與既有清冊、試點、金標與跨年資料按專案 UUID、名稱與已知別名、發行人、文件 SHA-256 檢查重疊。這是便利取樣，無法代表 WA／SA，亦未經第二位標註者複核。

| [逐案紀錄](../tests/evaluation/holdout_metrics.json) | 整列正確 | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 凍結的全文選列與模型流程 | 0/5 | 0 | 0 | 10 | 無預測 | 0% | 0% |
| 事後探索的表頭及目標列提示 | 4/5 | 8 | 0 | 2 | 100% | 80% | 88.89% |

先固定原表頁碼、行號、欄位及逐字答案雜湊，使用 b08a828 的全文流程。推論只取得文件、目標描述與欄位名稱。五案均為 NO_RESOURCE_TABLE，沒有模型呼叫。多行表頭、特殊單位及註腳是待改善項目。之後改以分類與表名尋找唯一候選列，連同標頭送入本機 Qwen2.5-7B-Instruct Q4_K_M，執行四次，ABX 未能唯一定位。後者已看過失敗案例，只作探索。兩次都計入漏失，不把數字一致當作含量、單位或權屬驗證。這組文件下次只能用於回歸。

- 正式索引使用 pypdf，另於本機核對 SHA-256 後重播 18 份資源報告共 1,566 頁。9 份 WA／SA 主樣本見 81 個原生候選，4 份跨年見 48 個，5 份新樣本見 0 個。候選數不代表找到正確的目標列。使用 Poppler 的既有主樣本與跨年診斷重播結果和下節完全相同。GIS 觀測重播也與既有紀錄相同，無新增權屬推斷。
- 正向發布採合成 PDF、版面快取與離線模型替身，涵蓋選表、完整列、雜湊重驗、GeoPackage 及 NetworkX。真實開發集 5 份文件 24 筆 PENDING 經暫存庫拒收，誤入 0 筆。正式庫 17 案，5/5 筆資源量證據可回查，全部限歷史研究。圖譜 298 節點、125 邊。未將真實文件送至外部模型，新增正式資源量 0 筆。尚無真實文件整套自動發布成功案例。
- 私有目錄須有允許本機處理的 PDF、模型與按專案 UUID 儲存的 holdout_references.json。真實推論須另備 llama-cpp-python 和 pdftotext。命令須在新的輸出目錄執行，保留每次原始結果及隔離紀錄。score 僅讀取已凍結的預測與答案並重播比對。公開庫不散布原件、回應或答案。

```bash
export PYTHONPATH=src:tests
D=data/research
python tests/evaluation/vertify_jorc_retrieval.py --mode live --local-rights-confirmed \
  --manifest tests/evaluation/jorc_holdout.json --directory "$D/pdfs" --model "$D/models" --output "$D/holdout"
python tests/evaluation/vertify_holdout.py "$D" --local-rights-confirmed --mode live
python tests/evaluation/vertify_holdout.py "$D" --local-rights-confirmed --mode score
```

## JORC 全文抽取與可信度驗證（2026-12-17）

[逐案結果](../tests/evaluation/jorc_metrics.json)以資源量為評測單位。主樣本 17 案共用 14 份 PDF，其中 10 案已有資源量抽取要求。其餘 3 案是礦權，4 案是背景，不把它們計為資源量成功案例。另用 [4 份跨年回歸文件](../tests/evaluation/jorc_regression.json)檢查同專案改版，不併入主樣本。

| 樣本 | 符合要求且逐值相符 | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|---:|
| WA／SA 資源片段 | 9/10 | 22 | 0 | 3 | 100% | 88% | 93.62% |
| 跨年回歸 | 4/4 | 10 | 0 | 0 | 100% | 100% | 100% |

**研究判定為 PARTIAL。** 這是查詢指定的欄位與原文一致性測試，輸入仍有專案、所需欄位及目標描述，部分含表號或年度。從全文搜尋候選時不傳入參考頁碼、行號或答案。模型只接收選定來源列及其標頭，不讀標準答案。選列和模型共用版面資訊，兩者相符仍可能一起選錯列。主樣本評分核對原始文件雜湊、參考頁、行段、欄名與逐字值。歷史樣本核對參考頁及原值。拒答計入漏失，數值錯誤同時計為誤報及漏失。未窮舉每份 PDF 的所有資源頁，不能把定位率當成 KPI-01。KPI-03、04 未達 95%，KPI-02 在本樣本符合門檻，尚無按專案隔離的新盲測結果。

- 先前限定來源詞值的測試有 5/10 個資源片段整列相符。本輪採 Poppler 25.03.0 解析整份原生文字，依表頭、分類、期別與單位定位，模型再從包含干擾值的原文抽取。兩輪使用相同主樣本進行開發，提示和前處理同時改動。早期試跑只傳部分欄名，導致鄰欄錯置。改為保留同列各欄名與其原值的配對後重新凍結輸出。
- 最終兩組實驗共 13 次本機 Qwen2.5-1.5B-Instruct Q4_K_M 推論，均無須升級。開發試跑曾使用 7B 模型重抽。兩者皆限本機，無外部 API 請求。測試未涵蓋新掃描頁 OCR 或遠端模型的品質。
- Yangibana 與 Browns Range 同時有可核對的獨立含量並通過 2% 驗算。6 案僅逐字相符。Mt Weld 的 CONTAINED REO 欄位與指定值相符，但計量基準尚待確認。Mangaroon 的 Yin 表存在不同邊際品位，表頭使用 t 而指定欄位為 kt，依原單位計算亦失衡。保留 3 個漏失，不推定單位。結果中的 checks_clear 僅用於診斷，原清冊的排除理由仍有效。正式新增 0 筆。
- 正式抽取與快照核對採用同一表頭和單位解析器。跨列、跨欄、重複或缺漏數值格均拒收。資源量文字與已對齊的噸位及 TREO 欄位同時存在時，路由模型的 OTHER 判斷不能直接丟棄該列。正式發布仍需獨立 PDF、版本與證據驗證。以 5 份開發報告重測 KPI-07，24 筆未通過發布條件的輸入，誤入庫 0 筆。原正式庫雜湊未變。

### 全文重播

需有合法本機使用權、依 SHA-256 命名的原件、下節所列的模型與獨立環境。所有輸出目錄必須使用新路徑。下列 LOCAL_PYTHON 指向已安裝 llama-cpp-python 的本機直譯器。評分環境採 repo 鎖定依賴。私有 native_references.json 以 project_id 為鍵，值為原始字串欄位字典，必須符合既有 pilot_evidence.json 的 reference 雜湊。填入項目僅限原先標註的資源量記錄。原件、答案、模型回應及隔離紀錄不隨公開儲存庫發行。

```bash
export PYTHONPATH=src:tests
E=tests/evaluation
D=data/research
"$LOCAL_PYTHON" "$E/vertify_jorc_retrieval.py" --mode live --local-rights-confirmed --manifest config/pilot_evidence.json --directory "$D/pdfs" --model "$D/models" --output "$D/retrieval_pilot"
"$LOCAL_PYTHON" "$E/vertify_jorc_retrieval.py" --mode live --local-rights-confirmed --manifest "$E/jorc_regression.json" --directory "$D/pdfs" --model "$D/models" --output "$D/regression"
uv run --offline --frozen python "$E/summarize_retrieval.py" "$D" "$D/jorc_metrics.json"
```

## WA／SA 真實資料補強（2026-12-17，研究用）

[專案與來源](../config/pilot_evidence.json)以 UUID 連回原清冊，收錄 14 份主文件及 4 份補充 PDF。使用原檔 SHA-256、PDF 頁序與 Poppler 25.03.0 的行號。每案一個指定片段，共 10 個資源片段、3 個礦權片段、4 個背景片段。多案共用一份年報，公告、簡報、季報和礦砂資料不能一概當作獨立的 JORC 稀土資源估計。原始切分僅保留作歷史索引。本次已查閱原留出組 8 案，日後獨立評測須另選未接觸的新文件。

### 模型實測

[執行摘要與逐案結果](../tests/evaluation/pilot_metrics.json)保留模型輸入輸出摘要或來源指紋，不含原件或真實回應。以 SHA-256 驗證 PDF，擷取預選頁面行段，再由本機模型抽取，核對整組欄位的原文、精度、單位基準與參考雜湊。數字千分位與末尾零也須一致。參考答案未放入提示。測的是指定片段的完全相符率，沒有測全文件自動尋表或正式發布流程。不可據此宣稱 KPI-01 至 KPI-07 或礦權歸屬正確率達標。

| 實驗 | 完全相符 | 資源片段相符 | 通過獨立含量驗算 |
|---|---:|---:|---:|
| Qwen2.5-7B-Instruct Q4_K_M，自由填值 | 5/17 | 2/10 | 0 |
| Qwen2.5-1.5B-Instruct Q4_K_M，限定來源詞值 | 10/17 | 5/10 | 1 |

首輪小模型自由填值試跑於第 4 案截斷，前 3 案不符，未計入兩次完整實驗。兩次完整實驗改變了提示和模型，無法把改善歸因於單一因素。第二次有 7 案不符。僅 Yangibana 同時通過含量驗算（誤差 ≤ 2%），仍限歷史研究。其餘 9 個相符片段只證明字面一致。兩次合計 34 筆結果均記錄於隔離區，無任何正式入庫或新增可排名專案。仍須解決的問題包括下列各項。

- Mt Clere 的 Tower 2023 表 1 和 2024 摘要品位不同。Mangaroon 年報第 4 與 53 頁的品位有差異，表內含量單位也有疑義。不得憑算式反推原文單位。
- Cummins Range 保留含釔口徑。Grass Patch 與 Mia 名稱對應待證。Iluka 第 169 頁的區域重礦物量不能套用到 Eneabba 或 Jacinth-Ambrosia 當專案 TREO。Boland 補充報告仍在編製首次估計。
- 公開礦權抽取使用 OpenAI gpt-5.4-mini，僅傳送識別號及登記狀態兩欄，store=false。8 批首次精確比對 175/196，未通過的 21 筆再分 5 批全數相符。檢查筆數、順序及每一筆正規化 ID 和原文狀態。此結果不證明專案擁有礦權。未將 PDF 傳至外部模型。

### 空間快照

[服務及原始雜湊](../tests/evaluation/pilot_layers.json)與[逐案觀測](../tests/evaluation/pilot_observations.json)按 2026-12-16 UTC 快照記錄。資料來自 WA DMPE／Data WA（DMIRS-003、MINEDEX DMIRS-001）、SA Department for Energy and Mining／SARIG（EL、ML）、Commonwealth of Australia／Geoscience Australia（港口、鐵路、輸電線）。來源與圖層年份見[資料目錄](../config/data_sources.yaml)。公開政府資料依 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 標示來源，經篩選、編號正規化、轉換座標和計算距離。發行人文件僅列引用索引，另依各自權利處理。

200 個候選礦權中有 196 筆多邊形。172 筆通過狀態及日期檢查，另有 12 筆非有效狀態、12 筆日期衝突。4 筆未匹配（Mt Mansbridge 一筆、Mangaroon 三筆），未推定撤銷。西澳從查詢索引選取候選幾何，快照未封存全州持有人名錄。2010 年代以來的歷史公告與目前州登記可能不同，不能用現況證明歷史所有權。

核對政府服務完整 ID 清單後，於 75 個港口、29,706 筆鐵路與 3,147 筆電網圖徵中計算 17 案的 51 個最近距離。一般以期內候選多邊形聯集為起點，交疊距離為零。North Stanmore、Eneabba 使用 MINEDEX 點位，Boland 使用發行人圖上估讀的井場點（MGA94 分帶 53），均檢查點落於多邊形內，屬空間代理。Jacinth-Ambrosia 另核對 SARIG 營運名稱。測地直線距離僅代表指定資料集，未驗證設施可用性、運輸路網、容量或全案邊界。匯出屬性 project_* 是專案觀測，in_distance_set 標示該圖形是否符合篩選，不應逐礦權相加。

### 重播

僅在已有合法本機權利與準備完成的獨立評測環境執行。下列命令由 repo 根目錄執行。GIS 需要鎖定回應原始位元組，以清單鍵名加 .json 儲存。服務為滾動版本，重新下載可能不符雜湊。變更快照須另建版本。匯出另需 GDAL ogr2ogr。本機模型在獨立環境使用 llama-cpp-python 0.3.38，權重檔名及 SHA-256 固定於抽取器。PDF 以雜湊加 .pdf 命名。輸出檔須為新路徑。線上評測會產生 API 費用。

```bash
export PYTHONPATH=src:tests
E=tests/evaluation
D=data/research
mkdir -p "$D"
python "$E/vertify_pilot_gis.py" "$D/layers" "$D/observations.json"
python "$E/export_pilot_map.py" "$D/layers" "$D/research.gpkg"
python "$E/vertify_pilot.py" --mode live --local-rights-confirmed --manifest config/pilot_evidence.json --directory "$D/pdfs" --model "$D/models" --output "$D/base.jsonl"
python "$E/vertify_pilot.py" --mode live --local-rights-confirmed --manifest config/pilot_evidence.json --directory "$D/pdfs" --model "$D/models" --output "$D/constrained.jsonl" --constrained
# 僅下列公開欄位評測讀取 AU_REE_KEY 或 OPENAI_API_KEY
python "$E/vertify_public_titles.py" --mode live "$D/layers" "$D/public.jsonl"
python "$E/summarize_pilot.py" "$D/pdfs" "$D/base.jsonl" "$D/constrained.jsonl" "$D/public.jsonl" "$D/review_queue.json" "$D/metrics.json"
```

## 發布治理與研究資料補強

- v3.1 W6.5.1–8。原有測試保留，補入依賴方向、路徑命名、CLI、人工核可、空間品質、遷移中斷及效能測試。自動化結果以對應 GitHub 分支的 CI 為準。
- KPI-06 在一批人工核可的歷史研究資料上回查原檔及正式庫。5/5 列均有證據，涵蓋 15 個數值欄位。含小計和總計，聚合只取三列明細。原始資料與核可內容僅留在本機。這項結果不代表完整試點抽取準確率。
- KPI-07 重播五份授權開發報告，在獨立暫存庫測試 24 列未核可輸入，誤入庫 0 列。這與核可後的正式快照分開評估。
- 空間庫有 17 個專案、83 筆礦權與 174 個設施。3 案共 9 筆距離僅在試驗視窗內測得，均標為 PARTIAL，正式距離特徵為空。舊庫已封存，遷移後以 QGIS 3.40.6 讀取 4 個 EPSG:7844 圖層。
- 本機合成效能基準以三次中位數呈現。每案一個簡單礦權及一個港口，17 案發布與重建約 0.025／0.006 秒，100 案約 0.154／0.037 秒。只測儲存及空間圖譜，未包含 OCR、真實大型線網與大量證據。數字隨硬體及快取而變化。

## 歷史紀錄索引

- [本體與文件來源](#本體與文件來源)
- [文件註冊與黃金集](#文件註冊與黃金集)
- [空間來源與礦權配對](#空間來源與礦權配對)
- [版面解析與 OCR](#版面解析與-ocr)
- [結構化抽取與驗算](#結構化抽取與驗算)
- [正式庫與圖譜](#正式庫與圖譜)

## 本體與文件來源

原始驗收階段為 Week 1。

W1.2–W1.4 提供九個正式 Pydantic v2 型別、可重生 JSON Schema、單位正規化和純函式檢核。W1.5 使用獨立命令核對已獲准的本機年報。正式入庫、跨公告截止日選版、人工覆核佇列持久化、OCR、LLM 與 MCDA 仍屬後續里程碑。失敗的模型驗證會拋出例外或傳回待審狀態，本套件不寫入 GeoPackage。

### 離線開發

以下皆從 repo 根目錄執行。準備環境時先用 `uv sync --locked --python 3.12`。核心依賴就緒後可斷網。

```bash
export PYTHONPATH=src
uv run --offline --frozen python -m schemas.export
git diff --exit-code -- schemas
uv lock --offline --check
uv run --offline --frozen ruff format --check .
uv run --offline --frozen ruff check .
uv run --offline --frozen mypy src
uv run --offline --frozen pytest -q
```

九份 Draft 2020-12 文件置於 [schemas/](../schemas/)。固定點 Decimal 在 JSON 使用字串，日期用 ISO 8601，時間需附時區，UUID 用字串，座標採 [經度, 緯度]。Python 端可使用 Decimal、UUID、date 及帶時區的 datetime。透過 `model_validate_json` 讀取 JSON，再用 `model_dump_json` 輸出。JSON Schema 檢查結構與欄位限制，跨欄位數學、幾何環閉合及授權一致性須再經 Pydantic 與領域函式。證據 UUID 所指的真實紀錄存在性須在整合層另查。

```python
from pathlib import Path
import json
from schemas import MineralResource, load_config
from validation.units import UnitNormalizer
from validation.checks import mass_balance

samples = json.loads(Path("tests/fixtures/domain/examples.json").read_text())
row = MineralResource.model_validate_json(json.dumps(samples["MineralResource"]))
units = UnitNormalizer(load_config().domain)
grade = units.convert("mass_grade", "0.12", "%", source_basis="TREO", target_basis="TREO")
assert grade.normalized_value == row.treo_ppm
result = mass_balance(row.tonnage_mt, row.treo_ppm, row.contained_treo_kt)
assert result.status == "NOT_REPORTED"  # 試算值不能當作原文證據
```

- `treo_columns` 使用已保留層級的表頭文字。遇歧義或同義重複欄，轉人工判定。扣鈰差異只在有揭露精度證據時給 `check_cerium` 明確 epsilon。正式模型採保守的零容差。
- `mass_balance` 要求獨立的原文含量。只有確認未揭露才用預設 NOT_REPORTED，抽取失敗明確傳入 missing_reason。超過 2% 必須送審，即使可用 report_increment_kt 解釋。
- `resource_metrics` 預設僅接受單一 EstimateSet 的已核可互斥列。跨域須傳入 selected_sets，由上游先確定同一專案與截止日、主情境、估計適用範圍及非重疊性。缺 MREO 或定義不全時報涵蓋率並保留缺值。除非可證明各域分類完整，勿設 complete_partition=True。

### 獨立下載工具

預設 pytest 用 MockTransport 與仿真工作階段，無外部服務。僅在來源許可下載、保存並用於研究時，才可在獨立連線環境執行以下命令。先核對[使用條件](https://www.asx.com.au/legals/terms-of-use)。--authorized 表示呼叫端已確認用途，並不授予權利。勿將 PDF、下載清單或 Cookie 放入公開 repo。

```bash
uv sync --locked --extra announcements
export PYTHONPATH=src
uv run --frozen --extra announcements python -m ingestion.markit AR3 HAS --authorized --list-only --output ../private-docs
uv run --frozen --extra announcements python -m ingestion.markit AR3 HAS --authorized --scrapling --match 'JORC|Mineral Resource|Annual Report' --output ../private-docs
```

可省略 --scrapling 改用 httpx 直接取得清單。使用 Scrapling 時需預備相容的 Chromium，例如在已安裝 Chromium 的 Linux 環境設定 `SCRAPLING_EXECUTABLE_PATH=/usr/bin/chromium`。每家公司使用新的匿名 StealthySession，僅將本次有效的同主機 Cookie 按路徑及期限在記憶體交給 httpx。禁止登入、匯入個人瀏覽器狀態、解挑戰或自動接受條款。未取得 Cookie 時，公開檔案仍可下載。各公司結束後隨機等待 2–5 秒，失敗亦等待。

工具依 data.symbol 比對公司，從 data.items 讀 documentKey，保留原始鍵及公告日期。僅查 API 當次回傳清單，服務可能只給五筆，即使要求 20 筆。未命中不能推論歷史無此公告。以固定 HTTPS 來源 /file/{documentKey} 串流，拒絕重新導向、非 PDF、截斷或超過 100 MiB 的回應。初步檢查 MIME、檔頭、結尾，完成才發布檔案，輸出 SHA-256。並非完整的 PDF 安全或簽章驗證。HTTP 拒絕或同意頁會停止該公司本輪下載、標記 REVIEW_REQUIRED，不自動重試。尚未建立 Week 2 文件註冊表。

實測 AR3 公告鍵 `2924-03170788-2A1714796` 來自 API 清單。其 SAEMC 簡報下載結果為 25 頁、7,437,043 bytes，SHA-256 為 `6a3fb93ab219f92807a8c93eeb31eef86d44971db58969e2d0dd407f85d588db`。該檔只作下載驗證，與下列六份文件獨立。公開回應未要求登入或同意，未測試受限下載。

### W1.5 開發報告欄位核對

人工查閱 [AR3 年報入口](https://ar3.com.au/annual-reports) 及 [Hastings 年報入口](https://hastingstechmetals.com/reports) 所連結的 2024–2026 年年報。選擇 JORC 資源量揭露中的 Indicated 列，於 [來源清單](../tests/evaluation/jorc_sources.json) 保存頁碼、雜湊、網址與少量核對數值。PDF 頁碼從 1 起算。這是開發文件的欄位對照，不是獨立的六份新估計、完整 Table 1 稽核或模型準確率測量。

|專案與年報|PDF 頁|噸位 Mt|TREO ppm|含量核對|
|---|---:|---:|---:|---|
|AR3 Koppamurra 2024|21|98|716|該列未列出含量|
|AR3 Koppamurra 2025|20|112|750|該列未列出含量|
|AR3 Koppamurra 2026|19|113|766|該列未列出含量，扣鈰值 502 ppm|
|HAS Yangibana 2024|10|19.51|8800|171.936 kt，誤差 0.1442%|
|HAS Yangibana 2025|17|19.51|8800|同一組數值重述|
|HAS Yangibana 2026|14|19.51|8800|同一組數值重述|

AR3 的 325 ppm TREO-CeO₂ 是邊界品位，2026 年的 25.3 是 MREO 佔 TREO 百分比，均不可當成 TREO 或 MREO 的 ppm。HAS 的 0.88% 轉成 8,800 ppm，171,936 t 轉成 171.936 kt。表內小計、儲量及其他分析物另列。不同年報的估計日期與版本仍須另核，不能疊加這些列。僅兩個專案，全部視為開發資料，後續須與獨立測試集隔離。

將有權使用的六份原檔依 URL 的檔名置於私有目錄，預備 Poppler 的 pdftotext 後執行：

```bash
PYTHONPATH=src uv run --offline --frozen python tests/evaluation/verify_jorc.py ../private-reports
```

程式核對檔案雜湊、指定頁與人工標註數值是否同列，再建立暫時的 Evidence 與 MineralResource、驗證兩份 JSON Schema 並回報驗算結果。未建立正式專案 ID 或核可版本，未持久化原文。版面或檔案變更必須重新查閱來源，不可直接更換雜湊。


## 文件註冊與黃金集

原始驗收階段為 Week 2。

研究紀錄日期為 2026-12-16。對照 [PLAN](../PLAN.md) 第 1、3、7 節。Week 2 的 SQLite 只作私有收件簿。未建立正式 GeoPackage、估計選版、OCR 或 LLM 管線。

### W2.1–W2.3 匯入、去重與歷史

先用 `uv sync --locked --python 3.12` 準備核心套件。pypdf 檢查頁樹與頁框，不要求能抽出文字。只接受受信任目錄內的一般 PDF，限制 100 MiB。拒絕連結、路徑跳脫、截斷、加密及不可讀文件。此檢查不保證所有頁面可渲染，也不提供惡意檔案隔離。

本機匯入清單為 JSON 陣列。以下為合成範例。檔案放在 data/dropzone，清單存為 data/local.json。僅在確認授權依據後才填入取得與保存許可，可在 filename 同層加入預期 sha256。

```json
[
  {
    "filename": "sample.pdf",
    "publication": {
      "provider": "Example",
      "event_key": "annual-2025",
      "title": "Example Annual Report",
      "published_at": "2025-09-01T08:00:00+08:00",
      "source_url": "https://example.org/sample.pdf",
      "rights": {
        "basis": "Synthetic local test document",
        "license_status": "RESTRICTED",
        "acquire": true,
        "retain": true,
        "external_llm_allowed": false,
        "redistribute": false
      }
    }
  }
]
```

```bash
export PYTHONPATH=src
uv run --offline --frozen python -m ingestion.intake data/local.json
```

- 以 SHA-256 命名 data/raw/pdf 下的內容，透過同檔案系統硬連結發布。每次重用都重驗。data/intake.sqlite 的 documents 一份內容一列。Document UUID 由內容雜湊產生。document_occurrences 依 provider、event_key、revision 分開保存事件、來源、權限與 Document 快照。不同公告即使內容相同，仍給不同 event_key。相同內容和事件重播會回傳原收據。
- 同一事件如更換內容或修正權限，在 publication 加上 revision_of（現行 occurrence_id）與 revision_reason。保留原始檔與舊收據。過時父節點、無理由修訂和無聲覆寫都會失敗。不同年度年報使用不同事件。Registry.history 查同一事件的版本，Registry.as_of 使用含時區的本機登錄及公告時間。礦床估計的適用日期、部分取代和撤回需另作 INV-06 判定。
- 逐項交易。收據以 JSON Lines 輸出。CLI 有失敗時結束碼為 1，仍處理後續有效項目。intake_failures 依清單列指紋和原因保留首次失敗，與後續資源列 review_queue 分開。若檔案發布後、交易提交前中斷，可能留下無索引的雜湊檔，重匯會核對後重用。
- 權限以每次發布為準。UNKNOWN、無取得或保存權均拒絕。外部處理和再發布預設關閉，啟用時須 VERIFIED 與明確授權。Registry.process_external 只接受最新且有外部處理權的事件，傳送前再驗內容。本週只測試替身回呼。收件簿、授權及原檔均留在私有目錄，限制該目錄的作業系統存取權。

#### 沿用 MarkitDigital 與 Scrapling

依 [本體與文件來源](#本體與文件來源) 預備 Chromium 及 announcements extra。以下範例僅供已獲來源許可時執行。連線下載與離線登錄分開。保留下載清單及授權檔，不提交原檔、Cookie 或私人清單。

```bash
export PYTHONPATH=src
mkdir -p data/dropzone
uv run --frozen --extra announcements python -m ingestion.markit AR3 HAS \
  --authorized --scrapling --output data/dropzone > data/markit.json
uv run --offline --frozen --extra announcements python -m ingestion.intake \
  data/markit.json --markit-rights data/rights.json
```

rights.json 是物件，鍵為「公司代碼/documentKey」，值為前述 rights 物件。只處理 DOWNLOADED，核對同名 PDF 的完整雜湊。LISTED 及 EMPTY_LIST 不產生文件。拒收回應不啟動重試。保留原工具每公司 2–5 秒隨機等待與同站暫存 Cookie 限制。原工具按鍵重用既有下載，若來源原鍵換檔，需使用新的私有下載目錄，核實後以本機修訂流程登錄。

本輪透過 --scrapling --list-only 查 NTU、MRD、PTR、KTA，各取得 5 筆，僅代表服務當次回傳。另以 Week 1 已取得的 AR3 簡報測試拒收，加密檔未登錄。成功串流至註冊的完整流程用合成 PDF 及 MockTransport 覆蓋。真實年報由先前的發行人來源取得。

### W2.4–W2.5 清冊與黃金集

[候選清冊](../config/pilot.json) 有 WA 13 案、SA 4 案。按發行人及專案隔離，專案數分為開發 3、驗證 6、保留 8。已釘選 UUID，名稱與代碼變更不重建 ID。階段、成因描述和範圍為初篩線索。清冊涵蓋礦山、黏土、礦砂共伴生、探勘及堆料對照。Boland 與 Grass Patch 僅列清冊。尚無完成版本及 GIS 審核的可排名專案。

[文件分割](../tests/fixtures/golden/split.json) 保留開發 5、驗證候選 5、獨立保留候選 5。另記 HAS 2025 為已查看的開發排除件。後兩組只有書目或公告指標，不使用其內容調參。尚需逐件核實授權、完整雜湊、相關表格、掃描品質、日期和轉載。PTR 簡報及 KTA 季報僅由公告清單選入，若不含目標表格須記錄流失並在凍結前補樣。未填的候選雜湊及日期為尚未查證。來源可查 [RareX](https://rarex.com.au/cummins-range-engineering)、[Adaven](https://adaven.com.au/financial-reports)、[Victory](https://investors.victorymetalsaustralia.com/reports)、[Iluka](https://www.iluka.com/investors-media/financial-results/)、[Northern Minerals](https://invest.northernminerals.com.au/financial-reports)、[Lynas](https://lynasrareearths.com/) 和 [Dreadnought](https://dreadnoughtresources.com.au/company-reports)。

|發行人與年份|PDF 頁次（從 1 起）|標註範圍|列數|
|---|---:|---|---:|
|[AR3](https://ar3.com.au/annual-reports) 2024|21|Koppamurra 表 1，2023 年 9 月|4|
|AR3 2025|20|Koppamurra，2024 年 9 月|4|
|AR3 2026|19|Koppamurra 全球資源表，含扣鈰與 MREO 占比|4|
|[HAS](https://hastingstechmetals.com/reports) 2024|10|Yangibana 表 2、Brockman 表 3|6|
|HAS 2026|14|Yangibana 表 2、Brockman 表 4|6|

逐表整理後另以原檔 SHA-256 與 Poppler 版面文字複核。本輪由 Codex 依表格整理與分次核對，尚未經人類獨立複標或仲裁。範圍限指定欄位，未全面標註報告所有頁或 Table 1。24 列共 66 個 Evidence，涵蓋噸位和 TREO 各 24、含量 10、扣鈰 4、MREO 占比 4。占比正規化為比例，不推算 MREO ppm。10 列揭露含量的資料符合 2% 容差，其他 14 列標 NOT_REPORTED。7 列總計與 2 列小計不參加累加。HAS 2026 第 14 頁表 2 標為 2023 年 10 月，第 15 頁內文另引 2022-10-11，保留衝突待覆核。所有資源列均為 PENDING。

#### 離線驗收與獨立重播

```bash
uv lock --offline --check
uv run --offline --frozen ruff format --check .
uv run --offline --frozen ruff check .
uv run --offline --frozen mypy src
uv run --offline --frozen pytest -q
PYTHONPATH=src uv run --offline --frozen python -m schemas.export
git diff --exit-code -- schemas
```

Python 3.11.18、3.12.14 分別通過 229 項，零失敗、零跳過，pytest-socket 禁網，未呼叫真實 LLM。T01、T22 見 [註冊測試](../tests/unit/test_registry.py)。[清冊](../tests/unit/test_pilot.py) 與 [黃金契約](../tests/unit/test_golden.py) 檢查樣本數、洩漏、INV-01、03–05、10、11 的相關欄位。此處不估算抽取 Precision、Recall 或 F1。

獨立重播需備妥有權保存的五份原檔、Poppler 的 pdftotext，以及依 split.json 中 key 對應的 rights 物件字典。每份 PDF 命名為 key 加 .pdf，私有檔案均在 data 下。程式只開啟 ANNOTATED 檔案。

```bash
PYTHONPATH=src uv run --offline --frozen python tests/evaluation/verify_golden.py \
  data/dropzone --root data --rights data/gold-rights.json
```

兩個 Python 版本均可由指定頁面唯一匹配 24 列。解析器有字重和交叉參照表警告，未影響本次頁碼與數值核對。重播後仍為 5 份內容及 5 個事件。SQLite 完整性及外鍵檢查通過。


## 空間來源與礦權配對

原始驗收階段為 Week 3。

2026-12-16 於 Australia/Perth 日期範圍內擷取。程式與開發樣本驗收完成。**17 案中有 3 案取得具頁碼的礦權表**。只核對已揭露的專案與礦權識別關係，未認定持有比例、權利延續、可採範圍或完整礦區位置。

### 配對結果

[開發案例](../tests/fixtures/gis/schedules.json) 取自 [AR3 2026 年報](https://ar3.com.au/annual-reports) PDF 第 33 頁，以及 [HAS 2026 年報](https://hastingstechmetals.com/reports) 第 99–101 頁。頁碼從 1 起算，礦權表基準日為 2026-06-30。原檔雜湊與公告日期見 [Week 2 分割](../tests/fixtures/golden/split.json)。排除 VIC 與非目標專案。同一專案可有多個礦權，代碼改變時沿用專案 UUID。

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

### 驗收範圍

|ID|本次證據|結論|
|---|---|---|
|T02、T03|更換發行人代碼保持 UUID，一案三張有效礦權，另測多案共用、別名、日期與位置衝突|通過|
|KPI-09|開發樣本未發現錯誤自動綁定，6 個未決案例均未綁定|開發集 0 件|
|KPI-10|已自動配對列對回 PDF 專案名稱、州別、編號、狀態，再對原始政府資料及版本|開發集 77/77，無獨立人工確認分母|
|KPI-11|待覆核 6/6 具原因及佇列證據，缺清冊表的 14 案另計|通過本次檢查|
|KPI-12|8/8 份快照具 SHA-256、擷取時間、來源 CRS，257/257 筆正規化資料連結版本|通過本次檢查|

[原檔交叉核對](../tests/evaluation/verify_gis.py) 以另一段程式比對相同發行人及政府來源。核對的是已整理的礦權清單，未測量從任意 PDF 自動抽取的召回率。KPI-09、10 尚未經獨立人工複標與保留集驗收。全案不得據此宣稱正式 100% 正確。

### 圖層與控制點

[來源契約](../config/data_sources.yaml) 記載服務 URL、來源目錄、涵蓋、授權及版本資訊。[試點設定](../config/gis.yaml) 限定 Geraldton 及 Port Adelaide 測試窗。[本次重播摘要](../tests/evaluation/gis_match_metrics.json) 保存快照指紋、筆數、原始 CRS 及 UTC 取得時間。下表資料均依 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 使用，程式進行區域篩選、欄位映射及投影轉換。

|來源與提供者|原始 EPSG|WA|SA|
|---|---:|---:|---:|
|[Data WA / DMPE 礦權 DMIRS-003](https://catalogue.data.wa.gov.au/dataset/mining-tenements-dmirs-003)|7844|77|—|
|[SA DEM / SARIG 礦產與蛋白石探勘許可](https://data.sa.gov.au/data/dataset/mineral-exploration-production-tenements)|7844|—|6|
|[Geoscience Australia 主要出口港](https://www.arcgis.com/home/item.html?id=8de4fa3964d2442d98d222f9e8c1ca1c)|3857|1|1|
|[Geoscience Australia 鐵路](https://www.arcgis.com/home/item.html?id=9dd0b398e56d4306b03b89050433febf)|3857|8|131|
|[Geoscience Australia 66 kV 以上輸電線](https://www.arcgis.com/home/item.html?id=70f23e91102a4d6899a776d093fa08ef)|7844|6|27|

WA 依 extract_da、SA 依 WFS 回應時間保留來源資訊。未提供圖層生效日的服務不得以下載日期代填。基設目錄更新年代不同，並非同日營運證明。礦權查詢限指定號碼，支援 WA 的 E、G、L、M、P 及 SA 的 EL。每州每次最多 100 筆編號，過大、空白、截斷、缺 CRS 或來源與範圍不一致的批次會中止。請縮小區域後另建快照。當前服務無法回推歷史，重播只接受取得日。

INV-09 以經緯順序儲存 EPSG:7844，EPSG:9473 計算單一礦權面積，GRS80 測地線檢查點距。使用獨立的 Web Mercator 公式與 MGA 50、54 分帶中央經線測試。兩個港口轉換結果與同圖層經緯欄位差距均小於 0.001 m，通過 2 m 開發檢查。這僅反映欄位一致性，不能推論實際測量精度。行政區使用粗略範圍檢查，專案幾何存在時附加相交檢查。開發清冊尚無獨立專案界線。模糊名稱相似度 0.8 僅產生候選。全域最近設施、線段內最近點、礦權聯集及正式 GeoPackage 留待 Week 6。不得將本次局部樣本直接用於排名。

### 操作與重播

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
PYTHONPATH=src uv run --frozen python -m gis.pilot --root data/spatial --live
PYTHONPATH=src uv run --offline --frozen python -m gis.pilot --root data/spatial
```

私有根目錄包含 raw/gis 下的原始 GeoJSON、snapshots/gis.json、parsed/gis 下的 tenements.json、infrastructure.json、report.json，以及 review/review_queue.json。收件與覆核採單寫入者批次，重播保留歷史裁決。不同快照使用獨立根目錄。公開 repo 僅保存合成幾何、來源索引、少量識別事實與驗證摘要。

使用 Week 2 私有年報、逐文件授權與 Poppler 執行以下核對。文件 key 為 7752458、7763164。原檔可能出現交叉參照表起始索引警告，本次 83 列均可唯一定位。只有相同原始快照應產生相同摘要，新抓資料要重新查核。

```bash
PYTHONPATH=src uv run --offline --frozen python tests/evaluation/verify_gis.py \
  data/dropzone --root data/spatial --rights data/gold-rights.json
```


## 版面解析與 OCR

原始驗收階段為 Week 4。

本週只產生候選頁和原文證據。未做 LLM 抽取、單位換算或資源量核可，沒有寫入 GeoPackage。下游仍須跑完整 INV-01～11。原文、模型輸出與權限檔只放私有目錄。

### 實作與證據

- [docling_parser.py](../src/extraction/docling_parser.py) 只接收本地 PDF 位元組。Docling 以 CPU、TableFormer ACCURATE 和 cell matching 執行，關閉內建 OCR，避免混入基線。拒收部分成功和有錯誤的轉換。兩個引擎都先核對 [資產清單](../config/extraction_assets.json) 的檔案 SHA-256，pytest 不會初始化模型。
- [table_parser.py](../src/extraction/table_parser.py) 以頁碼、物件參照、原文與框定位。PDF 頁碼從 1 起算，框以左上角為原點、單位為 PDF point。列欄從 0 起算，終點不含。保留原始 Docling JSON，含合併格、單位、註腳與圖塊。未明確連到表格的註腳留在頁上，避免自行指定所屬表。
- 跨頁先比較上一頁最後一表和次頁第一表的標題、分節、位置、表頭路徑與欄數。重複表頭允許換序。明確續表可承接表頭。JORC Table 1 無表頭時，須同節、上一表具完整三種欄名，且每欄左界誤差不超過表寬 3%。欄數破損或頁碼不明不強接。每段保有自己的列欄與表頭來源。
- INV-02 與 T04 透過既有 `treo_columns` 按階層表頭解析相鄰欄位，拒絕歧義。遇下一組氧化物表頭停止沿用前段標籤。原格中單位和數字黏合時仍保留原格。INV-11 所需的最終 Evidence 與單位解讀留給後續核可程序。
- [ocr_router.py](../src/extraction/ocr_router.py) 對疑似掃描、亂碼、預期表格缺失、具資源線索的圖片與數字欄缺漏做頁級分流。另讀 PDF 影像物件，以涵蓋 Docling 判為空表的內嵌點陣圖。PaddleOCR 以兩倍比例渲染，回傳辨識框、文字和信心，不覆蓋基線格位。空結果保留並列報，引擎異常會中止。OCR 框尚未等同核可的表格格位。
- [pipeline.py](../src/extraction/pipeline.py) 沿用 Week 2 的本地授權檢查，核對原檔完整 SHA-256、Docling 來源短雜湊和連續頁碼。每次使用新的執行目錄，按完整 SHA-256 分資料夾。保留 `layout.json`、`links.json`、`source.json`、`ocr.json`。來源或版面及資產清單雜湊衝突時拒絕重播。寫入一律使用新檔。
- [evaluation.py](../src/extraction/evaluation.py) 以資源量或儲量、分級、噸位、品位、邊界品位、估算章節等文字線索篩頁。兩組共用規則。混合組額外納入信心 ≥ 0.60 的 OCR 文字。選頁器不讀標準答案。漏跑任何一頁或任一預定 OCR 路由都不能出總分。

### 標註口徑與限制

[Week 2 書目及原始連結](../tests/fixtures/golden/split.json) 的 validation 五件全部納入。[Week 4 頁級標註](../tests/fixtures/layout/validation.json) 另鎖完整雜湊、頁數及關鍵頁，未改寫 Week 2 快照。先以原始 PDF 的文字和版面判讀，之後間隔核對。沒有獨立雙人仲裁。未開啟 holdout。文件包括資源量更新、探勘公告及年報，部分為重礦砂或儲量揭露，不能視為五份獨立稀土 MRE。

按實體 PDF 頁計，納入報告主體的定量資源量或儲量、分級與估算邊界品位、噸位品位曲線、年度存量與變動，以及 JORC Table 1 第 3、4 節和續頁。重複披露在不同頁各計一次。單純引述、同業類比、預期里程碑、探勘截距、方法與採樣章節、會計準備金、沒有列入正式估算的物料描述均不列入。頁面屬性不代表該專案已通過評分資格。

|文件鍵|判讀依據|關鍵頁|
|---|---|---|
|6173995|Cummins Range 更新、分級與 Table 1 第 3 節|1、2、5、6、12、33–41|
|6534161|Mt Mansbridge 探勘，其他礦床僅為類比|無，保留誤報|
|7745313|Splinter Rock 年報，含嵌圖|4、14、86|
|7754612|North Stanmore 資源量與儲量，包括重複披露|5、9、41|
|ILU-2025|Iluka 礦砂年度存量、變動及 JORC 分類|165、167–170|

KPI-01 按文件與頁碼配對，合併計算 TP / (TP + FN)，門檻為 99%。同步報告 TP / (TP + FP)。分母 0 記為無法評估。單一文件可能提供多個相關頁，頁面召回率不能解讀為新專案的成功率。Week 5 才檢驗欄位 Precision 和 Recall。

RQ1 另以 [14 個人工位置探針](../tests/fixtures/layout/probes.json) 檢視 Splinter Rock 第 86 頁 7 列噸位及 TREO。以原圖辨識地點和數值，框中心須在目標水平 ±10、垂直 ±6 點內，字串須逐字相同（含千分位）。這是單頁診斷，選取時已知該頁有嵌圖。不能推論其他表格的欄位準確率。

### 離線重播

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
export ASSETS="$PWD/data/weights" RUN="$PWD/data/layout/run-001"
"$DOC_PY" tests/evaluation/verify_offline.py --assets "$ASSETS" --stage layout --run "$RUN/smoke"
"$OCR_PY" tests/evaluation/verify_offline.py --assets "$ASSETS" --stage ocr --run "$RUN/smoke"
```

整合測試使用程式產生的文字與點陣 PDF，透過 Python audit hook 禁用 DNS、connect 及 sendto。它檢查原生頁、掃描分流、資源頁辨識和數值復原。真實文件僅在取得本地使用與保存權限後執行，`--mode live` 只啟用本地真實評測。以 Week 2 的 key 命名 PDF，`rights.json` 依 key 提供 `ingestion.local_importer.Rights`，無權限即停止。每次重跑請換新 RUN。

```bash
opts=(--mode live --assets "$ASSETS" --run "$RUN" --directory data/validation --rights data/rights.json)
"$DOC_PY" tests/evaluation/verify_layout.py "${opts[@]}" --stage layout
"$OCR_PY" tests/evaluation/verify_layout.py "${opts[@]}" --stage ocr
"$DOC_PY" tests/evaluation/verify_layout.py "${opts[@]}" --stage report
"$DOC_PY" tests/evaluation/vertify_treo_headers.py --mode live --assets "$ASSETS" \
  --directory data/development --rights data/rights.json \
  --gold tests/fixtures/golden/7752458.gold.json
```

前兩階段可加 `--key` 逐件執行，報告階段固定查完整五件。T04 使用開發集的相鄰欄位做受控重排，交換的是解析後的邏輯欄位，原始 PDF 和物理框不變。

### 2026-12-16 實測紀錄

完整驗證集共 372 頁。兩組的預測頁集合相同。下表的命中與誤報數適用兩組。[頁級評測明細](../tests/fixtures/layout/page_recall_metrics.json) 列出兩組逐件 TP、FP、FN、OCR 路由及跨頁分組，可由離線測試重新計算分數。只有在上述模型環境和授權資料齊全時才能重跑推論。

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


## 結構化抽取與驗算

原始驗收階段為 Week 5。

**2026-12-16 工程回歸通過，研究驗收部分完成。** 本週只產出具來源的候選、失敗歷史和當時可用的資源列選擇結果。沒有自動核可或寫入 GeoPackage。

### 交付範圍

|模組|行為|
|---|---|
|[模型介面](../src/extraction/llm_provider.py)、[固定回放](../src/extraction/mock_provider.py)|預設 mock。先查註冊發布事件及文件兩層權限。明確選擇 live 才能建立 SDK 客戶端，關閉 SDK 自動重試，要求嚴格 JSON Schema。模型只回傳頁面分類或候選原值。|
|[來源列](../src/extraction/source_rows.py)、[映射](../src/extraction/llm_mapper.py)|讀 Week 4 的原始表頭、列標籤、圖片框與註腳。逐欄比對原格、原值、原單位，按名稱解析 TREO 與扣鈰欄。比對獨立提供的專案、礦床、估計情境和邊界品位。產生 MineralResource 與 Evidence，狀態最高為 VALIDATED。|
|[流程](../src/extraction/workflow.py)、[覆核紀錄](../src/validation/review_queue.py)|依設定只讓可修正錯誤升級一次。首次失敗、升級預約及第二次回應分開保存，人工修正附理由和 UTC 時間。由來源 SHA-256、頁、表及列決定重試範圍。程序鎖、暫存檔、fsync、原子替換保障歷史。|
|[版本選取](../src/validation/selection.py)|要求含時區的截止時間，檢查生效日與發布時刻，按礦床、範圍、主情境及明確取代關係重播。去除儲量、替代情境、總計、小計、未核可和重複列。衝突用 select_or_review 整批隔離。|
|[欄位評測](../src/validation/field_scores.py)|以專案、文件版本、範圍、情境、頁表、分類、欄名、數值、單位做多重集合比對。錯配同時計 FP 和 FN，拒答保留分母，空分母為 null。|

#### 重要界線

- INV-01～04、10、11 沿用 Week 1 Decimal 正規化、2% 含量守恆及本體模型。來源未揭露含量須由獨立資料確認，列入 `context.not_reported`，狀態保留 NOT_REPORTED。有原始數值時不能用缺值理由隱藏。MREO 需可比較的氧化物定義與相同取樣基準，MREO/TREO 比例欄不能當成 ppm，U3O8 不能當成 U。
- INV-05～08 只在同一估計、完整互斥分類都有核可列時對照總噸位。若有原報告精度，透過 `Version.tonnage_increments_mt` 逐列提供顯示增量，按半個增量計入容差。無已知增量的列不增加容差。由上游提供 `coverage` 的互斥區塊 ID，部分取代須先分成可獨立追蹤的小範圍。撤回以具時間的獨立事件指向原版，保留當時的歷史快照。未連結的競爭版本送審。已選資料可交給 `resource_metrics`，沿用含量加權與高可信度比例規則。
- 來源上下文、邊界品位、礦床與版本關係須有獨立來源。此版不自動認定未知範圍，也不會從頁面標題產生正式主情境。OCR 備援只處理單一明確分類欄、單位帶和格位關係的簡單表。跨欄歧義與損壞的表格需要重解析或覆核。
- 預設 `config/llm.yaml` 的升級模型為 null。無第二模型、相同模型、無證據、無授權或超過次數都不會升級。中斷後已預約的升級次數仍視為已消耗。覆核重匯只修改候選，不改原格，不會呼叫模型。覆核檔含原始回應，須限本機私有使用。檔案鎖使用 Linux 的 fcntl。

### 執行方式

從專案根目錄操作。輸入為 Week 2 Registry 所在目錄及 Week 4 含各 SHA-256 子目錄的執行資料夾。使用 `occurrence_id` 選定發布事件。權限不能從另一筆同檔事件繼承。

```bash
export PYTHONPATH="$PWD/src"
uv run --offline --frozen python -m extraction.extract_resource --help
uv run --offline --frozen python -m extraction.extract_resource \
  --registry data/intake --run data/layout/run-001 --route-document "$OCCURRENCE_ID" \
  --output data/extraction/routes.json
uv run --offline --frozen python -m extraction.extract_resource \
  --registry data/intake --run data/layout/run-001 --job data/extraction/job.json \
  --fixtures data/extraction/mock-case --output data/extraction/attempt-01.json
uv run --offline --frozen python -m extraction.extract_resource \
  --registry data/intake --run data/layout/run-001 --job data/extraction/job.json \
  --correction data/extraction/correction.json --output data/extraction/review-01.json
```

- 每次使用新輸出檔。`--route-document` 做整份文件分類。低信心、未知分類或分類 JSON 格式異常保留頁面。單列命令獨立執行分流與驗算，先前已經覆核或保留重試紀錄時從歷史重新驗證。
- `Job` 使用 occurrence_id、page_number（從 1 起）、table_id（Docling 參照或 OCR）、row（從 0 起的當頁表格列，OCR 時為分類文字框在原始 words 的索引）和 context。context 要有 project、deposit、estimate（既有 EstimateSet 契約）、table_type 及 oxide_basis，另可提供 mreo_definition、same_sample_basis、not_reported。邊界品位以數字、單位、基準三者組成，缺一送審。
- 固定回放目錄需要 `route.json`、`extract.json`，啟用升級時另備 `escalate.json`。參考[合成範例](../tests/fixtures/llm/)。預設範例僅供合成案例，不能拿它的輸出估計真實模型表現。人工重匯檔包含非空 `reason` 和符合 [Candidate](../src/extraction/llm_provider.py) 的 `candidate`。保持原 job、來源及發布事件不變。
- 外部推論須另備 llm extra、有效模型及服務授權，明確使用 `--mode live`。全文件分流可能逐頁發出請求。只有 VERIFIED 且允許外部處理的文件才能送出。選配 `--escalation-model` 只適用獨立評測，不變更儲存庫預設值。這次未核實模型服務可用性，也未使用外部推論。

### 實測與限制

方法採用[欄位對照](../tests/fixtures/extraction/reference.json)與[逐文件結果](../tests/fixtures/extraction/local_run.json)。五份文件共 372 頁均核對本地權限、PDF SHA-256 及 Week 4 的版面與 OCR 來源。兩份文件的指定頁另做欄位抽查。兩次重播結果相同。人工指定頁、表、專案及氧化物基準，使用原生格位及 OCR 框依表頭讀取。沒有雙人仲裁，選樣及規則開發看過原文。未使用獨立保留集。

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
PYTHONPATH=src uv run --offline --frozen python tests/evaluation/vertify_resource_fields.py \
  --mode live --directory data/validation --rights data/rights.json \
  --run data/layout/run-001 --output data/extraction/local_run.json
uv lock --offline --check
uv run --offline --frozen ruff format --check .
uv run --offline --frozen ruff check .
uv run --offline --frozen mypy src
uv run --offline --frozen pytest -q
```


## 正式庫與圖譜

原始驗收階段為 Week 6。

本週依 [PLAN.md](../PLAN.md) §5、§7 實作。正式庫是私有的 `data/database/ree_master.gpkg`。公開版本包含程式、合成測試及重播方法。請勿提交正式庫、PDF、權限、覆核佇列或本機快照。

### 發布與回復

- `storage.snapshot.Snapshot` 接受完整快照，包含有時區的截止時間、來源版本、Week 2 Receipt、Week 3 實體及連結、Week 5 Version、Evidence、缺值原因與選用疊圖。提交新版本時帶齊舊發布、估計及證據。以新 UUID 和 supersedes_id 修訂估計。GIS 試點命令只適合建立或重播 GIS 版，不能用來清空已有資源的正式庫。
- `Repository(root).publish(snapshot)` 是唯一正式入口，也可傳入 JSON 字串或位元組。root 預設為 data，與 Registry 共用。先重驗模型、來源權限、註冊回條、PDF 位元組與頁數，再核對每個已揭露數值的文件、頁碼、格位或座標框、原值、單位與換算結果。可識別的同表列標籤必須一致。未報含量須顯式提供 NOT_REPORTED。這些驗證無法取代對 PDF 版面的人工核可。
- 只接收 APPROVED 的估計與資源。抽取或黃金集的 PENDING、VALIDATED 均不會自動升格。失敗批次送入 `review/review_queue.json`，以候選摘要與錯誤追蹤，修正後整批重新驗證。無法解析出文件時使用由批次雜湊生成的覆核識別碼。
- POSIX 單寫入鎖、逐連線外鍵、同檔案系統建立候選包與 SQLite 交易。寫入九類實體、關係、發布事件、版本期間、缺值原因、空間特徵與快照。Decimal 儲存為十進位文字，幾何儲存為 GDA2020 GeoPackage binary。先查外鍵、完整性、摘要與回讀一致性，再重建圖、核對端點與查詢。通過後保留舊版於 `database/snapshots/<UUID>.gpkg`，用原子替換更新正式路徑。相同快照重播沿用原檔。請勿直接從 QGIS 編輯或長時間持有寫入連線。
- `Repository.load(snapshot_id)` 讀取指定版本。`rebuild(as_of)` 選取截止時已存在的最新完整資料快照，禁止使用未來空間圖層。沒有當時快照會報錯。圖譜只在記憶體重建，無第二套持久化圖資料。NetworkXStore 提供 get_node、neighbors、get_subgraph、query_projects。

### 操作

在已備妥 uv 預設 dev 群組的 repo 根目錄執行。以下第一條命令需要 [空間來源與礦權配對](#空間來源與礦權配對) 私有 GIS 原檔和 manifest，會離線重算該目錄的解析產物與配對紀錄。PyQGIS 需另備系統環境。

```bash
PYTHONPATH=src uv run --offline --frozen python -m storage.pilot --gis-root data/spatial
QT_QPA_PLATFORM=offscreen /usr/bin/python3 tests/evaluation/verify_qgis.py data/database/ree_master.gpkg
PYTHONPATH=src uv run --offline --frozen python tests/evaluation/vertify_publication_gate.py \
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
    u_limit=Decimal("10"),
    th_limit=Decimal("20"),
)
print(repo.audit(), hits)
```

WA 專案按 INV-05～08 選定不重疊的主情境資源，排除替代情境、儲量、小計、總計。僅保留同基準、完整涵蓋且 Σ(T × MREO) ÷ Σ(T × TREO) > 0.25、距港口 ≤ 200 km、U 與 Th 分別嚴格低於門檻者。任一必要濃度缺值即不入選。結果帶快照和資源 UUID，可沿 SUPPORTED_BY、LOCATED_IN 追溯。

### 實測範圍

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

### 離線品質檢查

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


## 專案初始契約任務存檔

下列為專案建立時的歷史提示，現行工作依 [AGENTS.md](../AGENTS.md) 執行。

```text
請在 AU_REE 執行 v3.1 的 W1.1「本體與設定契約」。先讀根目錄 AGENTS.md、PLAN.md、pyproject.toml、config/ontology.yaml、config/domain_invariants.yaml、config/llm.yaml，檢查工作區現況，然後直接完成這一個切片。

本次僅在 src/schemas/ 實作可離線執行的 v3.1 設定讀取與結構驗證，在 tests/unit/ 和必要的 tests/fixtures/ 增加測試。沿用現有鎖檔。勿覆蓋啟動設定或他人變更。若已有實作，先驗證再補缺口。

1. 使用 Python 3.11 相容語法、pathlib、PyYAML 安全載入及 Pydantic v2。拒絕重複 YAML 鍵、未知型別、無效版本及缺少必要區段。錯誤訊息包含檔名和欄位路徑。匯入模組時不得讀網路、下載模型或執行外部 API。
2. 載入九類實體、十一種關係、欄位型別與 Enum。驗證唯一的實體表名、穩定 UUID 主鍵、nullable／default、Decimal 界限、list 元素型別、enum 引用、Entity.field 外鍵引用、關係端點及 derived_from。可用同一套描述模型驗證關係屬性。避免複製整份 YAML 到 Python。
3. 驗證三份設定版本一致，INV-01 至 INV-11 齊全。測試 2% 含邊界、未核可資料禁止寫入、預設 mock、缺夾具不切 live、外部處理需要授權、高階升級至多一次、未指定高階模型轉覆核。此處驗設定，勿聲稱數學或儲存管線已實作。
4. 對實際三份設定做正向測試，另以記憶體副本或 tmp_path 製造錯誤版本、重複鍵、未知 Enum、無效外鍵、錯誤端點、缺規則及不安全設定等負例。測試不得改寫正式檔案。所有 pytest 禁網，不讀取 API Key。
5. 在 repo 根目錄逐項執行並修正本任務造成的問題：
uv lock --offline --check
uv run --offline --frozen ruff format --check .
uv run --offline --frozen ruff check .
uv run --offline --frozen mypy src
uv run --offline --frozen pytest -q

本次不實作 W1.2 九類正式領域模型、W1.3 換算、W1.4 數學驗證或後續週次。禁止接外部服務、建立正式資料庫或偽造研究樣本。完成後依 AGENTS.md 用繁體中文報告實際檔案、命令、測試統計、真實 API 呼叫與限制，停在 W1.1。
```

W1.1 通過後再分別開啟 W1.2、W1.3、W1.4。五份已獲准開發報告的人工對照是 Week 1 另項驗收，合成測試無法替代。
