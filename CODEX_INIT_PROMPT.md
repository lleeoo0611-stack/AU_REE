# Codex Cloud 初始化｜AU_REE v3.1

選取 GitHub 的 `lleeoo0611-stack/AU_REE`，以包含這份文件的 main 為起點。Cloud 環境準備階段使用 Python 3.12 和 uv，在 repo 根目錄執行 `uv sync --locked --python 3.12`。只需下載套件，無須設定金鑰或模型。完成後可關閉任務網路。

## 第一個任務｜複製以下整段到 Codex Cloud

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
