# AU_REE v3.1｜Week 2 註冊與樣本

研究紀錄日期為 2026-12-16。對照 [PLAN](PLAN.md) 第 1、3、7 節。Week 2 的 SQLite 只作私有收件簿。未建立正式 GeoPackage、估計選版、OCR 或 LLM 管線。

## W2.1–W2.3 匯入、去重與歷史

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

### 沿用 MarkitDigital 與 Scrapling

依 [Week 1](WEEK1.md) 預備 Chromium 及 announcements extra。以下範例僅供已獲來源許可時執行。連線下載與離線登錄分開。保留下載清單及授權檔，不提交原檔、Cookie 或私人清單。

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

## W2.4–W2.5 清冊與黃金集

[候選清冊](config/pilot.json) 有 WA 13 案、SA 4 案。按發行人及專案隔離，專案數分為開發 3、驗證 6、保留 8。已釘選 UUID，名稱與代碼變更不重建 ID。階段、成因描述和範圍為初篩線索。清冊涵蓋礦山、黏土、礦砂共伴生、探勘及堆料對照。Boland 與 Grass Patch 僅列清冊。尚無完成版本及 GIS 審核的可排名專案。

[文件分割](tests/fixtures/golden/split.json) 保留開發 5、驗證候選 5、獨立保留候選 5。另記 HAS 2025 為已查看的開發排除件。後兩組只有書目或公告指標，不使用其內容調參。尚需逐件核實授權、完整雜湊、相關表格、掃描品質、日期和轉載。PTR 簡報及 KTA 季報僅由公告清單選入，若不含目標表格須記錄流失並在凍結前補樣。未填的候選雜湊及日期為尚未查證。來源可查 [RareX](https://rarex.com.au/cummins-range-engineering)、[Adaven](https://adaven.com.au/financial-reports)、[Victory](https://investors.victorymetalsaustralia.com/reports)、[Iluka](https://www.iluka.com/investors-media/financial-results/)、[Northern Minerals](https://invest.northernminerals.com.au/financial-reports)、[Lynas](https://lynasrareearths.com/) 和 [Dreadnought](https://dreadnoughtresources.com.au/company-reports)。

|發行人與年份|PDF 頁次（從 1 起）|標註範圍|列數|
|---|---:|---|---:|
|[AR3](https://ar3.com.au/annual-reports) 2024|21|Koppamurra 表 1，2023 年 9 月|4|
|AR3 2025|20|Koppamurra，2024 年 9 月|4|
|AR3 2026|19|Koppamurra 全球資源表，含扣鈰與 MREO 占比|4|
|[HAS](https://hastingstechmetals.com/reports) 2024|10|Yangibana 表 2、Brockman 表 3|6|
|HAS 2026|14|Yangibana 表 2、Brockman 表 4|6|

逐表整理後另以原檔 SHA-256 與 Poppler 版面文字複核。本輪由 Codex 依表格整理與分次核對，尚未經人類獨立複標或仲裁。範圍限指定欄位，未全面標註報告所有頁或 Table 1。24 列共 66 個 Evidence，涵蓋噸位和 TREO 各 24、含量 10、扣鈰 4、MREO 占比 4。占比正規化為比例，不推算 MREO ppm。10 列揭露含量的資料符合 2% 容差，其他 14 列標 NOT_REPORTED。7 列總計與 2 列小計不參加累加。HAS 2026 第 14 頁表 2 標為 2023 年 10 月，第 15 頁內文另引 2022-10-11，保留衝突待覆核。所有資源列均為 PENDING。

### 離線驗收與獨立重播

```bash
uv lock --offline --check
uv run --offline --frozen ruff format --check .
uv run --offline --frozen ruff check .
uv run --offline --frozen mypy src
uv run --offline --frozen pytest -q
PYTHONPATH=src uv run --offline --frozen python -m schemas.export
git diff --exit-code -- schemas
```

Python 3.11.18、3.12.14 分別通過 229 項，零失敗、零跳過，pytest-socket 禁網，未呼叫真實 LLM。T01、T22 見 [註冊測試](tests/unit/test_registry.py)。[清冊](tests/unit/test_pilot.py) 與 [黃金契約](tests/unit/test_golden.py) 檢查樣本數、洩漏、INV-01、03–05、10、11 的相關欄位。此處不估算抽取 Precision、Recall 或 F1。

獨立重播需備妥有權保存的五份原檔、Poppler 的 pdftotext，以及依 split.json 中 key 對應的 rights 物件字典。每份 PDF 命名為 key 加 .pdf，私有檔案均在 data 下。程式只開啟 ANNOTATED 檔案。

```bash
PYTHONPATH=src uv run --offline --frozen python tests/evaluation/verify_golden.py \
  data/dropzone --root data --rights data/gold-rights.json
```

兩個 Python 版本均可由指定頁面唯一匹配 24 列。解析器有字重和交叉參照表警告，未影響本次頁碼與數值核對。重播後仍為 5 份內容及 5 個事件。SQLite 完整性及外鍵檢查通過。
