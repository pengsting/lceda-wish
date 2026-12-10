# CLI 操作流程

命令從 Skill 目錄執行。用 `--help` 查看目前版本的選項。

## 本機原理圖審查

先取得通過驗收的需求單與生成報告。僅檢視與預覽可用：

```bash
python scripts/review_web.py --design design.json --report out/report.json
```

開啟命令輸出的 `http://127.0.0.1:8765/`。左側切換區塊或搜尋位號，右側查網路與接腳。能預覽網標在原導線上的位置，也能沿同軸直線微調雙腳元件。共用母線的接點保持原位，只伸縮所選支路。網頁、預覽和幾何核對在本機執行。套用修改時，腳本可自行開啟 EDA 的無頭會話。

要套用修改時，儲存並關閉報告所對應的單頁 EDA 工程，加上 `--project <工程.eprj3>` 啟動。預覽後再點「套用至工程」。工具會備份圖頁，保存後重開比對導線幾何、網標及網表。共用母線可能重新建立為新的導線群組，工具會核對其餘分支的端點與接點。使用「並排」同步檢視同一個功能區塊，橘色標出本次移動的網標或元件與導線。可點「放大變更」聚焦受影響的位置。也可切換單張「修改前」或「目前」。報告與圖頁已不同步時先取得最新輸入。

按「下載離線版」可將當前畫面、前後對照和網路資料儲存成單一 HTML。直接用瀏覽器開啟即可選區、搜尋元件和查網路。離線版供檢視，EDA 寫回在本機工作台進行。也可在命令加 --export-html out/review.html 從生成報告匯出。

可在可寫回工作台按「撤銷上一次改圖」，回復本次開啟工作台後最近一次套用的修改。工具會重開工程核對，並顯示撤銷前後的原理圖。

按「預覽位移」或「預覽位置」會開啟套用前的並排。左側是目前圖面，右側將預計位置與導線疊在淡化底圖上。確認後按「套用至工程」寫回，也可按「取消預覽」回到原畫面。預覽與取消期間工程保持原樣。

移動網標時，在同一條導線上選新位置。存檔後重開核對網標位置、所屬導線和網表。並排會放大新舊位置，橘色圓圈指出各自的網標位置。可點「回到區塊」查看周圍電路。

## 啟動與唯讀查詢

用嘉立創 EDA 專業版 4.1.94 或以上與官方 CLI。客戶端需已完成啟用，半離線工程使用既有本機資料。生成器內建環境自檢，跳脫生成流程排查環境時可單獨執行 `python scripts/preflight.py`。

```bash
python scripts/open_eda.py --project <工程名>
python scripts/open_eda.py --project <工程名> --check
python scripts/query_net.py --project <工程名> --page P1
```

開啟可見視窗用 CLI 的 `open --path`。已有目標工程的活動會話時，`open_eda.py` 會啟用既有視窗。用 `doctor` 的連線狀態與會話清單辨認 EDA 狀態。使用者手動開啟的 GUI 工作階段可能沒有工程路徑，可用 `--session` 或工程名定位。唯讀工具保留使用者視窗。查指定網路腳數可加 `--expect "GND=9,+3.3V=8"`。要讀 DRC 時加 `--schematic-drc`，此唯讀模式會把任何 DRC 條目列為需查看。

CLI 圖頁讀取順序見 [API 筆記](lceda-api.md)。依實際報告解析網表。生成器可能傳回 Protel2 文字或 `result.netPins`，使用 `gen.py` 的 `result_nets` 統一讀取。「讀取 GUI 網表」使用 JLCEDA JSON，接腳見 `components[].pinInfoMap`。平時看工具摘要，只有排查涉及的位號或網路時才抽取報告欄位。工具寫入前檢查目標工程的活動會話。確認只有其他可辨識工程的 GUI 視窗時，生成器可加 `--allow-gui`。

## 可選的模型 API

互動使用時，代理依已核對資料直接產生 `design.json`。可用 `python scripts/nl2design.py --prompt "需求" --print-prompt` 查看契約。在使用者選擇直連模型 API 時才依提供者配置 `OPENAI_API_KEY`、`OPENAI_BASE_URL`、`OPENAI_MODEL`。輸入須帶原廠資料摘錄及出處。直連模型缺少腳位或工作規格時，透過 `needsInput` 回傳必要缺項。預設一次呼叫，選用 `--repair-once` 時才追加一次格式修正。

## 增量改版與 DRC

- 在既有工程做局部修改，沿用[原地修改命令](inplace-revision.md)。`--into auto` 只復用同名工程。整頁重畫需要使用者明確同意及 `--full`。有原生區框或特殊佈線時，先核對命令支援條件。
- 需要比對追加設計時，生成基線時加 `--ledger out/base.json`。鎖定帳本包含器件識別、料號、位置和各網接腳。用 `scripts/revise.py --base base.json --revise revised.json --out out` 執行基線與改版驗證。改鎖定項只在授權範圍內用 `unlockComponents` 或 `unlockNets`。
- 授權執行 DRC 收斂時，用 `scripts/converge.py --design design.json --report out/report.json`。先查[錯誤策略庫](error-playbook.md)，無策略、同類問題連續兩輪無改善或到輪次上限時，交付實際問題清單和最後一次結果。
- PCB 僅依使用者本輪範圍推進。`pcbPlacement` 是佈局草稿。正式延伸到布線與製造時，另外驗證板框、實際封裝及坐標、未佈線、鋪銅及 DRC。`autoRouting` 作業完成後依實際布通數和 DRC 判定。
