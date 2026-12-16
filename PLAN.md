# AU-REE｜澳洲稀土技術文件、空間知識圖譜與多準則決策分析系統

**v3.1 Final MVP · WA／SA · 八週 · 15–20 個專案**
研究題目為「結合領域約束大型語言模型、空間知識圖譜與多準則決策分析之澳洲稀土礦業專案評估研究」。

本文件保留 v3.1 開發與驗收規格。現行操作、架構與執行結果請見 [README](README.md)、[開發規則](AGENTS.md) 及[研究驗收紀錄](docs/validation.md)。

## 1. 研究目的與樣本

在指定截止日，用合法可用的公告與 GIS 資料，比較同成因、相近階段專案的資源稟賦、地質可信度與基礎設施條件，協助決定下一輪技術查證優先序。結果限於樣本內的相對技術潛勢，不能推論全澳母體、投產機率、NPV、IRR、估值或投資報酬。

|研究問題|比較與驗證|
|---|---|
|RQ1 混合 OCR 能否改善複雜表格辨識？|同頁比較 Docling 單獨解析與啟用 OCR 備援後的格位、數值和漏頁|
|RQ2 領域約束能否減少錯誤？|同一抽取結果於驗證前後的 Precision、Recall、F1、拒答與人工作業量|
|RQ3 版本化圖譜能否避免重複計量？|人工標準答案、單純累加與依範圍選版的差異|
|RQ4 GIS 影響哪些篩選結果？|固定候選集，比較納入與移除 GIS 後的排名及原因|
|RQ5 成因與階段分群能否降低比較偏誤？|對照分群與未分群的可比性及翻轉案例，未分群結果只供研究診斷|

WA 與 SA 共 15–20 個專案，文件可多於專案。按成因、階段、年份、樣式、掃描品質與替代邊界品位選樣，優先形成可比較群。記錄清冊、來源、流失、缺值、涵蓋與排除原因。開發 5 份、驗證 5 份、獨立保留 5–10 份。按專案隔離版本與轉載，交叉重疊須揭露。開發集定義契約，驗證集調整模型與門檻，保留集只供凍結後驗收。若據此再調參，須另備獨立驗證集。

優先雙人標註與仲裁，人力不足採間隔複核並揭露。黃金資料包括公告、日期、礦床、估計情境、頁表格、分類、噸位、品位、含量、單位、註腳及標準化值。保留真實資料的授權限制。

## 2. 系統架構與資料所有權

```mermaid
flowchart TD
    A[授權 PDF Dropzone] --> B[Document Registry 與 SHA-256]
    B --> C[Docling 版面和格位]
    C --> D{頁面與區塊品質}
    D -->|低| E[PaddleOCR 與跨頁重建]
    D -->|正常| F[保留原格與註腳]
    E --> F
    F --> G[頁面分類及 Structured Outputs]
    G --> H[Pydantic 與 Python 領域驗證]
    H -->|可升級且未重試| I[高階模型一次]
    I --> H
    H -->|未解決| J[review_queue.json]
    J -->|來源更新後重新驗證| H
    H -->|通過| K[身分對齊與估計版本]
    L[州與聯邦授權 GIS] --> M[快照與 CRS 標準化]
    M --> K
    K --> U{原始 PDF 與格位獨立比對}
    U -->|一致| N[空間特徵與系統驗證資料]
    U -->|不一致或不足| J
    N --> O[(GeoPackage / SQLite)]
    O --> P[GraphStore / NetworkX]
    O --> Q[分層決策矩陣]
    Q --> R[AHP / TOPSIS / 敏感度]
    O --> S[展示用 GeoPackage / QGIS]
    P --> T[Streamlit / Leafmap]
    R --> T
    R --> S
    R --> U[評估報告與重播清單]
```

唯一正式結構化資料為 data/database/ree_master.gpkg。原始 PDF、GIS 快照與解析產物以雜湊連結，保留原始版本。圖譜、展示檔和排名均可重建。禁止兩套資料庫分別修改同一事實。

|目標路徑|責任與介面|
|---|---|
|config/|[本體](config/ontology.yaml)、[驗證](config/domain_invariants.yaml)、[LLM](config/llm.yaml)。後續增 data_sources.yaml、gis.yaml、mcda_weights.yaml|
|src/schemas/|entities、resource、evidence、spatial。Pydantic v2 與可重生 JSON Schema|
|src/ingestion/|local_importer、registry、gis_client。檔案、事件、httpx／OWSLib|
|src/extraction/|docling_parser、ocr_router、table_parser、llm_provider、llm_mapper、mock_provider。只產候選與證據|
|src/validation/|units、mass_balance、semantic_rules、review_queue。確定性規則不依賴模型|
|src/resolution/|entity_matcher、estimate_selector。比對特徵與身分分離|
|src/gis/|crs、spatial_analyzer、infrastructure。GeoPandas、Shapely、pyproj|
|src/storage/|schema、repository、geopackage、snapshot。正式寫入唯一入口|
|src/graph/|base、networkx_store、queries。GraphStore 提供 rebuild、get_node、neighbors、get_subgraph、query_projects|
|src/mcda/|matrix、stratifier、ahp、topsis、sensitivity。只讀核可矩陣，不呼叫 LLM／OCR|
|src/dashboard/、src/cli.py|app、map_view、project_view。經查詢服務讀取，不直接修改原始事實|
|tests/|fixtures/{documents,tables,gis,llm,golden}、unit、integration、regression、evaluation|
|data/|dropzone、raw/{pdf,gis}、parsed、review、database、snapshots。受限資料留在私有儲存|
|outputs/|gis、mcda、reports、manifests。由固定快照輸出|

Phase 2 才擴展全澳、自動授權監控、原生 Cypher 引擎、完整 OreReserve、MetallurgyTest、ReviewDecision、EvaluationRun 實體、網頁覆核、CRITIC、VIKOR、Monte Carlo、歷史回測及經濟分析。MVP 保留相關原始證據、修訂紀錄與評估清單。

## 3. 蒐集、解析與證據

1. 逐來源登錄取得、保存、外部處理與發布權限。Local Dropzone 檢查 PDF 格式與可讀性，按 SHA-256 去重內容，另存 document_occurrences 發布事件。相同內容不同公告須保留來源及個別權限。無授權不得自動存取 ASX。政府地圖入口須另核實機器介面及許可。
2. 正常文件依序 REGISTERED → PARSE_PENDING → PARSED → EXTRACTED → VALIDATED → APPROVED。檔案狀態與列狀態分開。原始文件不可覆寫。標準資料的九類實體、各欄位、型別、Enum 與十一種關係以 ontology.yaml 為準。穩定 UUID 跨代碼及名稱變動沿用。
3. Docling 精確表格模式保留層級表頭、合併格、頁碼、格位、單位、註腳、跨頁關係與 Table 1。Markdown／HTML 只作閱讀及模型輸入。掃描、亂碼、漏表、內嵌圖片、數字缺漏須在頁面或區塊觸發 OCR。跨頁優先重建表頭。
4. Stage 1 尋找資源量、儲量、品位、更新、邊界品位、取樣及冶金頁。低信心保留。Stage 2 擷取原值、分類、專案、礦床、情境與證據。LLM 不判定正式數值、版本或核可狀態。驗證先查授權與證據，再查結構、語義及數學。
5. Stage 3 只允許符合 llm.yaml 的可修正異常升級一次，保存兩次輸出並重跑所有驗證。缺證據、模型未設定或重試失敗送覆核。未授權時任何外部路由均不得啟動。原文未揭露保留缺值。預設 mock 缺夾具即失敗，禁止切到 live。
6. 候選失敗寫 data/review/review_queue.json。以 review_id、document_id、page_number、field_name、original_value、corrected_value、error_code、validation_error_pct、escalation_attempts、status、review_reason、reviewed_at 記錄。原子替換、保留歷史、重匯去重，來源修正後重新驗證。人工標註僅供研究評測。新資源資料由系統驗證，無人工放行。批次依序執行清單註冊、關係解析、表群辨識、逐列抽取、獨立 PDF 比對及交易發布。僅 live 可自動發布，mock 僅產生候選。

## 4. 領域約束

[domain_invariants.yaml](config/domain_invariants.yaml) 提供機械契約與合成案例。正規化數值用 Decimal，百分比與比例明確分開。所有分母先檢查零與缺值。

|規則|必要行為|
|---|---|
|INV-01|礦石量 Mt、品位 ppm、含量 kt、距離 km、面積 km²。t→Mt 除百萬，kt→Mt 除千，%→ppm 乘萬。元素與氧化物不得直接等同|
|INV-02|以表頭路徑和格位辨識 TREO 與扣鈰值。扣鈰 ≤ 總值 + 原報告精度容差，相等可接受。逆序先標語義衝突，確認對調才報 SWAP_ERROR|
|INV-03|同氧化物籃子與取樣基準要求 0 ≤ MREO ≤ TREO。無法確認可比性時隔離相應指標|
|INV-04|計算含量 kt = Mt × TREO ppm ÷ 1000。絕對差除以原始揭露含量 ≤ 0.02，先比較再捨入。超標、零分母送審。原文確實未揭露為 NOT_REPORTED，其他規則通過可保留基礎列，推算值不能自證|
|INV-05|只在同一估計、情境與互斥完整分區中對總量。M+I 合併列不得與其明細共計。小計、總計排除，分類不全不可硬算|
|INV-06|固定 as_of_date 與時區，published_at、effective_date 均不得晚於截止點。按當時可見的修訂、撤回及部分取代範圍選主情境，排除儲量與替代 cutoff。先以 resource_id 固定粒度再接證據與空間表。只用核可且範圍不重疊資料，情境不明隔離|
|INV-07|MREO 比例 = Σ(T × MREO ppm) ÷ Σ(T × TREO ppm)。同涵蓋範圍與籃子，不平均列比率。部分缺值只報涵蓋度，不能外推全案|
|INV-08|高可信度比率 = (M + I) ÷ (M + I + Inferred)，以噸位計。分母不明則缺值|
|INV-09|保存原 CRS，7844 存幾何，9473 量面積，GRS80 測地或驗證過的局部投影量距|
|INV-10|未知、未揭露、未適用、提取失敗、無來源與不可比均以 null 及原因表達，禁止靜默補零|
|INV-11|正式資源列必有可解析的 evidence_ids。關鍵數值須定位檔案雜湊、頁碼、格位或座標框、原值及單位。衍生值須能追溯輸入|

## 5. GIS、資料層與圖譜

- 登錄圖層提供者、服務 URL、授權、涵蓋、原始 CRS、版本、生效日、取得時間及雜湊。優先 WA DMPE、SA SARIG 和 Geoscience Australia。先用州別、權利種類、官方編號，再核對歷史別名和位置，模糊配對只產候選。允許多對多與有效期間，未決不強制綁定。
- 必備專案、礦床、礦權、港口、鐵路與輸電網。水源、保護區及 Native Title 依可用性分層。輸出 tenement_area_km2、dist_port_km、dist_railway_km、dist_grid_km、dist_water_km、protected_overlap_pct、native_title_overlap_pct。起點、最近設施 ID、方法與圖層版本須保存。線段內最近點、相交零距離和跨分帶要有獨立參照。
- 重疊率 = 100 × 面積(研究範圍聯集 ∩ 同類圖層聯集) ÷ 面積(研究範圍聯集)。點位、缺層與零分母回傳缺值。Native Title 申請、裁定、協議分列，不據重疊推論禁採。直線距離不代表運能、供電或水權。
- GeoPackage 登錄空間中繼資料、索引、唯一約束，逐連線開啟外鍵，使用交易及參數化查詢。除本體表外登錄發布事件、缺值原因、版本期間及 snapshot_metadata。按來源快照產生候選包，驗證、算特徵、重建圖、核對 ID、端點、數量及抽樣查詢，完成才原子切換。中斷沿用舊版，重播不得重複或丟失證據。
- 單一查詢服務按截止日找 WA、含量加權比例 > 0.25、港口 ≤ 200 km、U 和 Th 各自嚴格低於設定 ppm 門檻、APPROVED 且證據完整的專案。25% 不入選，25.01% 通過比例條件，200.01 km 不入選。缺任一濃度不得自動通過。

## 6. 分層 MCDA 與交付

評估單位為專案 × 成因 × 截止日，按當時階段再分群。離子吸附機制須有證據，未確認黏土、礦砂、碳酸岩、鹼性岩及其他分開。探勘無資源量者保留清冊。PFS／DFS 合為可研，其餘階段各自分組。n=0 無資料，n=1 個案，n=2–3 描述比較，n≥4 才作探索性 TOPSIS。跨群、跨候選集或跨日期的分數不得直接比較。

|指標|計算／方向|納入方式|
|---|---|---|
|C01、C02|Σ(T × MREO ppm) ÷ 1000 kt、含量加權 MREO 比例，效益型|核心，檢查重複賦權|
|C03|M+I 噸位占比，效益型|核心|
|C04–C06|港口、鐵路、電網距離 km，成本型|核心，固定起點定義|
|C07、C08|各自 Σ(T × 品位) ÷ ΣT 的 U、Th ppm，成本型|條件式，報覆蓋噸位，僅作代理|
|C09|保護區重疊率，成本型|條件式|

核心缺值排除並記錄。條件式不足按整群移除，常數欄移除，剩餘權重重新歸一，無區分能力則不排名。不得依個案變更權重。回收率與成本留待 Phase 2。

1. 開發試算構面為資源 40%、可信度 20%、基設 30%、環境 10%。正式 AHP 保存專家來源、互反矩陣、群別與版本，主特徵向量歸一。CI=(λmax−n)/(n−1)，適用 RI 時 CR=CI/RI ≤ 0.10。失敗不得標為正式專家權重。另做等權基準。
2. TOPSIS 每欄除以平方和開根號後乘權重，效益型正理想取最大、成本型取最小，負理想相反。計算到兩理想點的歐氏距離 D+、D−，按 D−/(D++D−) 降冪，同分並列。零分母不強排名。用手算核對套件設定。
3. 各權重分別乘 0.9、1.1 再全體歸一。輸出基準、最佳與最差名次、幅度、Top-k 保持率、首名翻轉、等權與逐項移除分析。調整權重只重算矩陣與地圖。
4. 保存 run_id、snapshot_id、as_of_date、timestamp、來源與圖層版本、資料及權重雜湊、程式和演算法版本、群別、矩陣、有效權重、排除與結果。展示包與正式庫分離。地圖區分已評分、資料不足、待覆核、未納入、未涵蓋。
5. outputs/gis/ree_pilot.gpkg 及 Streamlit／Leafmap 提供地圖篩選、專案歷史與證據、同群排名雷達圖、敏感度和資料品質。mcda/ 匯出 decision_matrix、rankings、sensitivity、exclusions CSV。reports/ 匯出 research_report、extraction_quality、data_quality、limitations Markdown。manifests/ 匯出 dataset_manifest 與 evaluation_manifest JSON。

## 7. 八週時程與放行條件

|週次|交付與驗收|
|---|---|
|Week 1 本體|W1.1 讀取並檢查 YAML、本體及 Enum。W1.2 九實體 Pydantic、Evidence 與 JSON Schema 對照。W1.3 正規化。W1.4 含量、語義、2% 及加權純函式。人工對照 5 份開發文件。T04–T11、T15、T17 的契約案例與品質檢查通過|
|Week 2 註冊|Local Dropzone、發布事件及權限清冊。T01、T22。完成 5 份黃金標註與分割清單，登錄 15–20 個候選專案及來源|
|Week 3 GIS|WA／SA 礦權和基設來源、CRS、控制點及有效幾何；T02、T03。報自動配對率、未決與覆核率。驗收 KPI-09 至 KPI-12|
|Week 4 解析|跨頁、註腳、嵌圖、亂碼、換欄與漏表實測。固定 OCR 資產離線跑整合測試，驗證集查 KPI-01 及 T04|
|Week 5 抽取|具備 mock、結構化抽取、一次升級、日期與情境選取、覆核重匯。T05–T15、T21、T22。驗證集查 KPI-02 至 KPI-08 並分列人工前後結果|
|Week 6 正式庫|GeoPackage、空間特徵、圖譜、快照、複合查詢、歷史重播與失敗回復。T11–T18、T23。QGIS 可開檔|
|Week 7 評估|雙維度分層、AHP、TOPSIS、手算對照、缺值與退化矩陣、等權及敏感度。T19、T20、T24、T25。驗收 KPI-13、14、17|
|Week 8 結案|獨立保留集驗收全部 KPI，交付展示包、互動地圖、品質與研究報告、樣本排除表、README、CI 與重播清單。點選專案可追至來源頁碼及分數細項|

### 研究品質與工程 KPI

以手工標註為分母。專案、版本、分類、情境、欄位、單位及數值均正確才記 TP。錯配同時計 FP 和 FN。漏頁、漏格與拒答計入 FN。Precision=TP/(TP+FP)，Recall=TP/(TP+FN)，F1=2PR/(P+R)。分母為零標示無法評估。逐欄、逐文件列出分母及不確定性，分開報告自動與覆核結果。Mock 通過不能替代實測。

|ID|驗收門檻|
|---|---|
|KPI-01|關鍵資源頁面 Recall ≥ 99%|
|KPI-02|核心欄位 Precision ≥ 95%|
|KPI-03|核心欄位 Recall ≥ 95%|
|KPI-04|核心欄位 F1 ≥ 95%|
|KPI-05|受檢單位換算錯誤 0 件，列受檢數|
|KPI-06|正式資源量證據覆蓋率 100%|
|KPI-07|已知失敗資料錯誤入庫 0 件|
|KPI-08|黃金案例資源重複計量 0 件|
|KPI-09|黃金案例錯誤自動綁定 0 件|
|KPI-10|已確認礦權配對正確率 100%|
|KPI-11|未決配對標記率 100%|
|KPI-12|來源版本及 CRS 紀錄 100%|
|KPI-13|有效權重和與 1 相差 ≤ 1e-8|
|KPI-14|相同設定與快照評分可重現率 100%|
|KPI-15|預設離線測試全部通過，列出跳過或未執行範圍|
|KPI-16|預設測試真實 LLM 呼叫 0 次|
|KPI-17|重算權重觸發 OCR／LLM 0 次|
|KPI-18|試點清冊 15–20 個專案，另報可排名數|

### 必測回歸案例

|ID|輸入|預期|
|---|---|---|
|T01|重匯同 PDF|單一內容，保留不同發布事件|
|T02|股票代碼變更|專案 UUID 不變|
|T03|一案三張礦權|三筆有效關聯|
|T04|TREO 與扣鈰欄交換|依表頭辨認，格位正確|
|T05|1.2% TREO|12,000 ppm|
|T06|100,000 kt 礦石|100 Mt|
|T07|100 Mt × 1,200 ppm|120 kt|
|T08|誤差恰為 2%|通過|
|T09|誤差略大於 2%|待覆核|
|T10|MREO > TREO|隔離|
|T11|缺少或無效 evidence_ids|禁止正式入庫|
|T12|舊版 80、新版 100 Mt|不同截止日分別得 80、100 Mt|
|T13|加替代情境 60 Mt|主情境仍為 100 Mt|
|T14|再加儲量 40 Mt|仍為 100 Mt，禁止 240 或 280 Mt|
|T15|90、10 Mt，TREO 均 1000 ppm，MREO 200、600 ppm|24%，禁止 40%|
|T16|40% + 40% 共用 10%|聯集覆蓋 70%|
|T17|缺 U 或 Th|null 且不自動通過篩選|
|T18|港口恰為 200 km|符合 ≤ 200 km|
|T19|群組一案|個案無排名|
|T20|所有指標相同|無強制優勝者|
|T21|升級後仍失敗|覆核並禁止再次升級|
|T22|無外部處理權|真實 API 呼叫 0 次|
|T23|圖重建中斷|舊完整快照可用|
|T24|權重調整|OCR／LLM 呼叫 0 次|
|T25|同輸入、版本、設定|重算結果一致|

## 8. 凍結範圍與完成定義

開發前先固定欄位與規則。最終評測前凍結 OCR 門檻、實體比對閾值、高階模型、正式 AHP、GIS 容差、條件指標涵蓋率、U 與 Th 門檻、時區與截止日、授權清單。紀錄版本、選擇理由與改動影響。未確認不得虛構。

**已凍結決策**
ADR-01 本地授權優先 · ADR-02 GeoPackage 正式來源 · ADR-03 NetworkX · ADR-04 圖可重建 · ADR-05 九實體 · ADR-06 穩定 UUID · ADR-07 Docling + PaddleOCR · ADR-08 模型可換且只升級一次 · ADR-09 強制證據 · ADR-10 容差 2% · ADR-11 版本與情境隔離 · ADR-12 含量加權 · ADR-13 7844／9473／測地 · ADR-14 成因 × 階段 · ADR-15 AHP + TOPSIS · ADR-16 小群限制 · ADR-17 離線測試 · ADR-18 原值不可覆寫 · ADR-19 評估可重播 · ADR-20 MVP 範圍隔離。

**工期控制**
Week 3–5 先處理配對、複雜表格及語義誤判。授權不足改用合成或已授權樣本，樣本稀疏不跨群湊數，模型變更保留版本重驗。P0 保留契約、證據、數學、估計選取、正式庫、離線與實測品質。P1 保留基本 GIS、圖、排名與地圖。P2 可縮減動態圖、排版及附加背景圖層。

**完成條件**
交付清冊與涵蓋、授權黃金集、可重建資料及圖、驗證與覆核、分群與排名、敏感度、地圖、研究對照與限制、版本清單、README、鎖檔、品質檢查及重播步驟。若實測未達目標，可標示為研究原型並列出缺口，不得宣稱正式通過。

參考 [JORC 2012 §36 與 Table 1](https://www.jorc.org/docs/JORC_code_2012.pdf)、[ASX 條款](https://www.asx.com.au/legals/terms-of-use)、[WA DMPE](https://www.wa.gov.au/organisation/department-of-mines-petroleum-and-exploration)、[SARIG](https://map.sarig.sa.gov.au/)、[GA](https://www.ga.gov.au/)、[NNTT](https://www.nntt.gov.au/)、[GeoPackage](https://www.geopackage.org/spec140/)、[模型生命週期](https://developers.openai.com/api/docs/deprecations)。實際研究須登錄各報告適用規範、資料版本、下載日和授權。
