# 智慧校務多 Agent 治理系統（School Agent Hub）

> **零本機常駐背景服務｜100% 掛載於 GitHub 雲端全自動運行**
> 由 **GitHub Actions（每小時整點自動排程）** 驅動多 Agent Maker-Checker 閉環治理管線，並透過 **GitHub Pages** 即時呈現互動式校務治理指揮中心。

---

## 一、 系統架構與閉環治理機制

本系統模擬台灣國民中小學／高中職校務行政實務，建立 **「1 總控 + 3 執行專員 (Maker) ⇄ 1 嚴格稽核官 (Checker)」** 之多 Agent 閉環架構：

```mermaid
flowchart LR
    O[Agent 00<br/>總控指揮中樞] --> M1[Agent 01<br/>公文政策剖析員]
    O --> M2[Agent 02<br/>晨間決策快報秘書]
    O --> M3[Agent 03<br/>行政簽呈函稿起草員]
    M1 --> C{Checker Auditor<br/>五維度品質稽核官}
    M2 --> C
    M3 --> C
    C -->|未達門檻自動退回精修| M3
    C -->|PASS 放行寫入狀態| S[(pipeline_state.json)]
    S --> P[GitHub Pages<br/>互動式治理指揮中心]
```

### 8 小時循環管線（`Hour 01` ~ `Hour 08`）

| 階段 | 任務名稱 | 主責 Agent | 放行門檻 |
|---|---|---|---|
| **Hour 01** | 晨間公文收發與政策掃描 | `agent_00` × `agent_01` | ≥ 85 分 |
| **Hour 02** | 深度政策條文剖析與跨處室衝擊評估 | `agent_01_doc_analyzer` | ≥ 85 分 |
| **Hour 03** | 校長室晨間決策快報生成 | `agent_02_morning_brief` | ≥ 85 分 |
| **Hour 04** | 行政簽呈與對外函稿初稿起草 | `agent_03_official_draft` | ≥ 85 分 |
| **Hour 05** | Maker-Checker 閉環修訂與合規強化 | `agent_03` ⇄ `checker` | ≥ 90 分 |
| **Hour 06** | 跨處室資源調度與風險控管檢核 | `agent_00` × `agent_02` | ≥ 88 分 |
| **Hour 07** | 全案合規總稽核與簽核放行評定 | `checker_auditor`（終審） | ≥ 92 分 |
| **Hour 08** | 日終治理總結、知識歸檔與隔日排程 | `agent_00_orchestrator` | ≥ 88 分 |

> 完成 `Hour 08` 後，下一次整點排程將自動把該循環歸檔至 `cycle_history`，並滾動進入下一校務治理主題（`Cycle N+1`），永續不中斷運行。

---

## 二、 專案檔案結構

```text
school-agent-hub/
├── .github/
│   └── workflows/
│       └── hourly_agent_runner.yml   # GitHub 雲端每小時自動推進排程
├── agents/
│   ├── agent_00_orchestrator.md      # 總控指揮中樞系統提示詞
│   ├── agent_01_doc_analyzer.md      # 公文政策智能剖析員 (Maker)
│   ├── agent_02_morning_brief.md     # 晨間決策快報秘書 (Maker)
│   ├── agent_03_official_draft.md    # 行政簽呈與函稿起草員 (Maker)
│   └── checker_auditor.md            # 嚴格行政品質稽核官 (Checker 閉環驗證)
├── scripts/
│   └── run_step.py                   # 雲端執行腳本（串接 google-genai 推進每小時任務）
├── data/
│   └── pipeline_state.json           # 紀錄 8 個階段（Hour 01 ~ Hour 08）狀態與日誌
├── docs/
│   ├── index.html                    # 互動式校務 Agent 治理指揮中心網頁 (GitHub Pages)
│   └── pipeline_state.json           # 自動同步之 GitHub Pages 靜態資料鏡像
├── requirements.txt                  # Python 依賴套件 (google-genai, pydantic)
└── README.md                         # 雲端系統操作說明
```

---

## 三、 GitHub 雲端設定與啟用步驟

### 1. 啟用 Gemini 即時 AI 推論（選填，建議設定）
本系統預設使用官方 `google-genai` SDK（Interactions API）呼叫 `gemini-3.8-flash`。
- 前往本專案的 **Settings → Secrets and variables → Actions → New repository secret**
- 新增名稱：`GEMINI_API_KEY`
- 貼上您的 [Google AI Studio API Key](https://aistudio.google.com/apikey)
- （選填）可在 **Variables** 新增 `GEMINI_MODEL` 自訂模型名稱（預設為 `gemini-3.8-flash`）。

> **免停機保護機制**：若尚未設定 `GEMINI_API_KEY`，雲端排程會自動以內建「結構化校務模擬引擎」順暢推進所有 8 個階段並在儀表板清楚標示模式；一旦補上 Secret，下一次執行即自動切換為 **Gemini Live 即時 AI 推論**！

### 2. 確認 GitHub Actions 寫入權限
前往 **Settings → Actions → General → Workflow permissions**，確認已勾選 **Read and write permissions**（workflow YAML 已內建 `permissions: contents: write`）。

### 3. 手動立即推進或重設循環
除了每小時整點（`cron: "0 * * * *"`）自動推進外，您隨時可以：
1. 打開 **Actions → Hourly School Agent Governance Runner**
2. 點擊 **Run workflow**
3. 選擇留空（自動推進下一小時）、指定 `step`（`1`–`8`）、勾選 `simulate` 或勾選 `reset` 重設至 Cycle #1。

### 4. 開啟互動式治理儀表板（GitHub Pages）
前往 **Settings → Pages**，設定 Source 為 **Deploy from a branch** → Branch `main` → Folder `/docs`。啟用後即可透過您的 `https://<username>.github.io/school-agent-hub/` 瀏覽即時儀表板。
