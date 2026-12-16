# AU_REE · v3.1 Week 1 操作與驗收

W1.2–W1.4 提供九個正式 Pydantic v2 型別、可重生 JSON Schema、單位正規化和純函式檢核。W1.5 使用獨立命令核對已獲准的本機年報。正式入庫、跨公告截止日選版、人工覆核佇列持久化、OCR、LLM 與 MCDA 仍屬後續里程碑。失敗的模型驗證會拋出例外或傳回待審狀態，本套件不寫入 GeoPackage。

## 離線開發

以下皆從 repo 根目錄執行。準備環境時先用 `uv sync --locked --python 3.12`，亦支援 3.11。核心依賴就緒後可斷網。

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

九份 Draft 2020-12 文件置於 [schemas/](schemas/)。固定點 Decimal 在 JSON 使用字串，日期用 ISO 8601，時間需附時區，UUID 用字串，座標採 [經度, 緯度]。Python 端可使用 Decimal、UUID、date 及帶時區的 datetime。透過 `model_validate_json` 讀取 JSON，再用 `model_dump_json` 輸出。JSON Schema 檢查結構與欄位限制，跨欄位數學、幾何環閉合及授權一致性須再經 Pydantic 與領域函式。證據 UUID 所指的真實紀錄存在性須在整合層另查。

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

## 獨立下載工具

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

## W1.5 開發報告欄位核對

人工查閱 [AR3 年報入口](https://ar3.com.au/annual-reports) 及 [Hastings 年報入口](https://hastingstechmetals.com/reports) 所連結的 2024–2026 年年報。選擇 JORC 資源量揭露中的 Indicated 列，於 [來源清單](tests/evaluation/jorc_sources.json) 保存頁碼、雜湊、網址與少量核對數值。PDF 頁碼從 1 起算。這是開發文件的欄位對照，不是獨立的六份新估計、完整 Table 1 稽核或模型準確率測量。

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
