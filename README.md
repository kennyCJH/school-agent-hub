# 智慧校務多 Agent 治理系統

GitHub Actions 每小時觸發一次，GitHub Pages 顯示八階段進度與稽核紀錄。案例採用內建合成資料，文件一律是待人工簽核的草稿。系統不需要本機常駐程序。

| 階段 | 任務 |
| --- | --- |
| Hour 01 | 總控接案與配置 |
| Hour 02–03 | 公文政策剖析與稽核 |
| Hour 04–05 | 晨間決策快報與稽核 |
| Hour 06–07 | 簽呈、函稿起草與稽核 |
| Hour 08 | 結案與人工簽核交接 |

每次排程最多執行一個階段。退件時，下一次執行會由 Maker 依 Checker 意見修訂，後續再送審。第三次退件後暫停流程。API 錯誤會在下一次排程重試。結案後排程仍會觸發，直到管理員選擇重置才重新呼叫 Gemini。排程在每小時第 17 分觸發，GitHub 可能延後執行。

## 部署

1. 將本目錄推送至 GitHub，並將 `main` 設為預設分支。此工作流需要 GitHub Actions 能將狀態提交至 `main`。
2. 在 **Settings → Secrets and variables → Actions** 新增 repository secret `GEMINI_API_KEY`。可選擇設定 repository variable `GEMINI_MODEL`，預設為 `gemini-3.8-flash`。
3. 在 **Settings → Pages** 選擇 **GitHub Actions** 作為來源。
4. 到 **Actions → 校務 Agent 與儀表板 → Run workflow** 選擇 `advance` 推進一階段，或用 `publish` 只發布進度。Pages 網址顯示於部署紀錄及 **Settings → Pages**。

`reset` 會清空目前輪次的狀態與日誌，下一次排程從 Hour 01 開始。Git 歷史會保留歷次提交。未啟用 Pages 時，推進工作仍可能已提交狀態，可在啟用後用 `publish` 補發。

## 資料與操作

`data/pipeline_state.json` 保留合成案例所有草稿與稽核意見，供下一階段交接。公開儀表板使用經欄位白名單處理的快照，只含階段、次數及固定格式的事件。公開儲存庫的狀態檔與 Git 歷史亦可公開閱讀。請僅使用合成或已獲准公開的資料。

可在有 Python 的環境一次性產生快照：`python scripts/run_step.py --snapshot docs/pipeline_state.json`。此動作無需 API 金鑰。
