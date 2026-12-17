# AU_REE｜Codex 執行規範

適用本儲存庫。開始時先讀 [PLAN.md](PLAN.md) 與當次任務涉及的設定，檢查分支、既有變更與測試。以 v3.1 WA／SA MVP 為基線。首次開發請閱讀 [操作及架構](README.md)。

## 施作前先查公開解法

每次開始功能開發或修正前，先在 GitHub 公開儲存庫搜尋相同限制，查看相關 issue、PR 或原始碼。在 PR 說明或既有驗收紀錄簡述來源連結、可採用的做法、適用限制與驗證方式。找不到合適案例時記錄查詢範圍與結果。不得把私有文件、密鑰、未公開的資料值或內部路徑送進搜尋。

優先以現有模組、標準函式庫及已鎖定的依賴實作可驗證的改善。引入新依賴須說明現有方案的缺口，檢查授權、維護狀態、離線重播及導入成本。借鑑設計時以本專案契約與測試驗證，遵守上游授權。

## 五條鐵律

1. **離線優先。** 預設 pytest 與 CI 僅用 tests/fixtures/ 及 llm.mode=mock。pytest-socket 禁止網路。禁止自動下載權重、讀取真實憑證、呼叫真實 LLM 或 GIS。缺 mock 即測試失敗。OCR 整合要預備模型資產。真實評測用獨立命令，需明確授權、設定 live 且文件允許，不能混進 pytest。
2. **禁止靜默入庫。** 按 config/domain_invariants.yaml 執行 INV-01～INV-11。誤差 > 2%、MREO > TREO、未知單位、缺證據、情境／版本／配對衝突等寫 data/review/review_queue.json，禁止寫入 GeoPackage。首次失敗也保留。升級或覆核後重新驗證全部規則，只有通過系統獨立交叉驗證的版本可自動入庫。確認原文未報含量時記 NOT_REPORTED，不得冒充驗算通過。
3. **一次一個任務。** 在指定模組及必要測試內工作。先補測試、再實作、再檢查。通過後回報並停在本切片，除非使用者另有指示。不要預建後續週次的空殼模組或順便重構無關程式。
4. **保留歷史證據。** 原文、雜湊、頁碼、表格、原值及原單位不可變。另存版本、修正值、原因、時間與適用範圍。禁止用估算值充當原始揭露，禁止以新版改寫舊快照。
5. **缺失不補零。** 以 null 及 missing_reason 區分未報、抽取失敗、不可比較等。禁止一律 fillna(0)。若核心資料不足，保留清冊、涵蓋及排除理由。

## 介面與工程約束

- config/ontology.yaml 管型別和端點，config/domain_invariants.yaml 管規則，config/llm.yaml 管模型。用安全載入器，拒絕重複鍵、未知型別與懸空引用。不得用 eval 執行設定。文件與契約衝突時指出差異，禁止默默變更驗收條件。
- Python 3.11／3.12、Pydantic v2、pathlib、型別標註。標準化數值用 Decimal，保留精度與原始單位。MCDA 可用 NumPy。YAML 字串與 Pydantic UUID／日期／Decimal 間設明確轉換邊界。
- 資源估計以截止日、礦床、範圍與情境選取。禁混資源量與儲量，禁止固定欄位位置、硬編碼公司或測試答案。未知成因不預設為硬岩，禁止跨群比較 TOPSIS 分數。
- 正式資料只能經 repository 寫入，SQL 參數化、連線開外鍵、交易可回復。NetworkX 可重建。儲存 7844、面積 9473、距離用測地或驗證過的局部投影。前端不寫正式資料。
- 此為公開 repo。只提交合成或具再發布權的樣本。禁止提交密鑰、.env、原始受限文件、真實模型回應、data/、outputs/、虛擬環境與權重快取。逐檔檢查 diff，禁止整個工作區盲目加入版本控制。
- 不為通過檢查而移除案例、放寬門檻、跳過測試或關閉網路保護。不要自行加入 Phase 2 功能。架構改動列出原因、影響與驗收差異。

## 環境與品質檢查

工作目錄為 repo 根目錄。首次在可下載依賴的 Cloud setup 階段執行下列命令。以已安裝的 3.11 代替 3.12 亦可。

```bash
uv sync --locked --python 3.12
```

Week 1 只安裝核心與預設 dev 群組。後續按任務選用 sources、announcements、gis、documents、ocr、pdf-tables、table-magic、llm、graph 等 extras。每次變更套件前先核對實際匯入與使用成效，未實作的功能不預裝依賴。低命中率的比較工具按需單獨安裝，移除前檢查是否仍支援必要的重播或回歸測試。OCR 的 PaddlePaddle 執行後端、模型與 QGIS 需按平台另備。禁止將這些資產下載放進測試。變更依賴才更新 uv.lock，審查鎖檔來源與差異。

每個程式任務須有實際 src 與測試，完成後執行以下命令。若任務需 extras，確保準備及執行期間使用相同 extras。缺少環境時回報確切依賴，不用測試階段連網補裝。

```bash
uv lock --offline --check
uv run --offline --frozen ruff format --check .
uv run --offline --frozen ruff check .
uv run --offline --frozen mypy src
uv run --offline --frozen pytest -q
```

只有設定與文件的初始提交尚無 src 或 tests。此時檢查鎖檔、TOML、YAML 與對照關係，明示尚未執行專案測試。pytest 未收集案例不算通過。

## 命名、文件與分支

- 程式、函式、測試、資料夾及夾具按長期功能命名，例如 vertify_resource_fields.py、test_geopackage.py。禁止用週次、衝刺、里程碑、版次或單一測試編號取代功能名稱。資源欄位、發布門檻、TREO 表頭三支評測腳本沿用 vertify_ 前綴。週次與 KPI 編號只作規格、註解、測試追蹤和歷史版本識別。
- 根目錄 Markdown 限 README.md、AGENTS.md、PLAN.md。維護單一 [研究驗收紀錄](docs/validation.md)，按主題更新原章節。不再逐次新增研究報告。私有執行輸出留在 data/ 或 outputs/。
- 開發及測試使用以功能命名的獨立 GitHub 分支，從最新 main 建立。所有新功能、修正、設定及文件變更都須在 GitHub 功能分支開發與測試。禁止直接修改或推送 main，必須經由分支合併。使用者已授權 Codex 在任務範圍內自動合併。確認最新提交的品質檢查及雙版本 CI 通過後以 GitHub Pull Request 合併到 main，禁止強制推送。功能與測試分支於 PR 合併後，先確認 main 已包含 PR 的變更、合併後 CI 已通過且遠端分支頂端仍是已測試的提交，再刪除該遠端分支並確認刪除。若有新提交、未合併變更或其他工作仍在使用，保留分支並回報。不得刪除主分支。提交前逐檔審查，確認離線 CI 與 tests/test_repository_conventions.py。
- 正式資源資料由系統交叉驗證原始 PDF、格位、數值、版本與來源後自動發布，保存規則、雜湊、時間和機器判定。不得要求人工核可、以模型自行核准或讓 mock 入庫。無法驗證者隔離並記錄原因。歷史限定資料不得納入評分，局部 GIS 距離只作觀測。

## 回報

以繁體中文回報任務 ID、PASS／PARTIAL／BLOCKED、變更檔案、規則與測試 ID、執行命令及通過／失敗／跳過數、網路與真實模型呼叫情形、未完成事項與已知限制。區分安裝、離線測試及真實評測。未實測的研究 KPI 不得標為通過。
