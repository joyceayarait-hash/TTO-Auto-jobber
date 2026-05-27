# CLAUDE.md — TikTok One Auto

本文件供 Claude Code（claude.ai/code）在本项目目录下工作时阅读。新会话会自动加载本文件作为 context。

---

## 1. 项目是什么

TikTok One 商单半自动化处理工具。**三段式流水线 + 两道人工审核**，目标是让团队在 Windows 上把"抓单 → 分类筛选 → 匹配达人 → 发邀请"这个每日重复流程自动化掉，但**关键决策点保留人工 Excel 审核**。

```
[准备] 用户登录好 TikTok One
   ↓
[1·抓取] uv run tiktok scrape → 审核表A.xlsx
   ↓
[人工 A] Excel 中 accept 列填 Y/N
   ↓
[2·匹配] uv run tiktok match 审核表A.xlsx → 审核表B.xlsx
   ↓
[人工 B] Excel 中确认达人分配
   ↓
[3·执行] uv run tiktok invite 审核表B.xlsx → 自动发邀请
```

技术栈：Python 3.11+ / uv / Playwright（M1 引入）/ pandas + openpyxl / SQLite / Click + Rich。

---

## 2. 严格规则（不要违反）

1. **和 Field_MVP 严格隔离。** Field_MVP 在 `/home/jiarubat/projects/Field_MVP/`（WSL 文件系统），本项目在 `C:\projects\tiktok-one-auto\`（Windows 文件系统）。**绝不**引用、读取或修改 Field_MVP 的文件，绝不复用其代码。两者只是同一个用户的两个不相关项目。
2. **邀请动作必须经过人工审核。** 即使后续做了任何"一键执行"功能，也**不许**跳过人工审核 B。
3. **代码标识符用英文**（文件名 / 函数 / 变量 / 类型）。文档、CLI 输出、配置值（如分类关键词）可以中文，因为对应真实业务数据。
4. **uv 是唯一环境管理工具**。不要建议 `pip install`、`python -m venv`、`conda` 等。所有命令都是 `uv add ...` / `uv run ...` / `uv sync`。
5. **质量门**：`uv run ruff check .` 和 `uv run pytest`（如有测试）必须通过才算完成。
6. **达人库 / SQLite 历史 / 抓取快照永远不入 git**（已在 `.gitignore` 中）。

---

## 3. 架构决策（已锁定，改动前请先和用户确认）

- **三个 CLI 命令独立**：`scrape` / `match` / `invite`，Excel 在中间传递。每段都能单独重跑。
- **两道人工审核闸门**：审核表 A（哪些单要接）+ 审核表 B（达人分配）。Excel 里用 `accept` 列（Y/N）作标记。
- **7 日同项目去重**：同一达人 7 天内不能被分配给同一项目的多个商单。`data/history.sqlite` 存所有发出过的邀请；窗口长度在 `config/runtime.yaml` 的 `dedup.project_window_days`。
- **达人池按品类隔离**：商单分类为 `game` 则**只**在游戏达人池中匹配；`lifestyle` 同理。节省时间也减少错配。
- **随机分配策略**：默认 `least_recent`（最久未被分配的达人优先），追求覆盖广度；可在 `config/runtime.yaml` 切到 `uniform`。
- **邀请人数**：等于商单"需求达人数"字段；不够时**有多少邀多少**，不强行凑数。
- **分类**：纯规则版起步（`config/categories.yaml`）。LLM 兜底是未来可接的 hook，**不要在 M0–M3 引入**。
- **筛选器可扩展**：`config/filters.yaml` 里每个 filter 是一个独立块，新增维度只需加一个 yaml 块 + 一个 filter class。

---

## 4. 数据模型（M0 草稿）

```
Order
  order_id          # TikTok One 唯一 id
  project_id        # 同一项目可能在 7 天内发多个商单（要看 history)
  title / brand / description
  region            # 地区代码（影响 TikTok One 切地区）
  category          # game | lifestyle | reject  (由 classify.py 填入)
  required_creators # 商单需要的达人数
  raw               # 原始数据快照（便于日后扩字段）

Creator
  creator_id        # 内部唯一 id（可用 TikTok handle）
  handle            # TikTok One 搜索用的用户名
  display_name
  category          # game | lifestyle
  region
  active            # Y/N
  notes

Assignment (history.sqlite)
  project_id, creator_id, assigned_at, order_id, status
```

---

## 5. 目录结构

```
C:\projects\tiktok-one-auto\
├── CLAUDE.md             ← 本文件
├── README.md
├── pyproject.toml
├── .gitignore
├── config/
│   ├── categories.yaml   ← 分类规则（关键词驱动）
│   ├── filters.yaml      ← 筛选器链
│   └── runtime.yaml      ← 路径/超时/dedup 窗口
├── data/                 ← 本地私有，不入 git
│   ├── creators.xlsx     ← 用户维护的达人库（待生成模板）
│   ├── orders/           ← 每日商单快照
│   ├── reviews/          ← 审核表 A / B
│   └── history.sqlite    ← 邀请历史
├── src/tiktok_auto/
│   ├── __init__.py
│   ├── cli.py            ← Click 命令入口
│   ├── models.py         ← Order / Creator 等 dataclass
│   ├── io_excel.py       ← 读写达人库 / 审核表
│   ├── history.py        ← SQLite 包装
│   ├── classify.py       ← (M1) 规则分类器
│   ├── filter.py         ← (M1) 筛选器链
│   ├── scrape.py         ← (M1) Playwright 抓单
│   ├── match.py          ← (M2) 达人匹配
│   └── invite.py         ← (M3) Playwright 发邀请
├── tests/
└── logs/
```

---

## 6. 进度状态

### M0 · 项目骨架（进行中）

**已完成**
- ✅ `pyproject.toml`（uv 项目；deps：click / pandas / openpyxl / pyyaml / rich；dev：pytest / ruff）
- ✅ `.gitignore`
- ✅ `README.md`（用户向的简介 + 三段流程图）
- ✅ `config/categories.yaml`（含 reject/game/lifestyle 三组规则）
- ✅ `config/filters.yaml`（region / brand 黑白 / category / budget / max_required 五个 filter 块）
- ✅ `config/runtime.yaml`（paths / dedup / invite / scrape / match 各段参数）

**未完成**
- ⏳ `src/tiktok_auto/__init__.py`
- ⏳ `src/tiktok_auto/models.py` — 定义 `Order` / `Creator` / `Assignment` dataclass
- ⏳ `src/tiktok_auto/io_excel.py` — 达人库 Excel 读取（pandas + openpyxl）
- ⏳ `src/tiktok_auto/history.py` — SQLite 包装：`record_assignment()`、`creators_assigned_in_window(project_id, days)`、初始化 schema
- ⏳ `src/tiktok_auto/cli.py` — Click CLI，三个命令的 stub（先打印 "not implemented yet"）
- ⏳ 生成 `data/creators.xlsx` 模板的辅助脚本（写一行命令 `uv run tiktok init-creators-template`）
- ⏳ 一个最小 smoke test（验证配置能加载 + SQLite 能初始化）
- ⏳ 跑通验收：`uv sync` → `uv run tiktok --help` 三个命令出现

### M1–M5 · 未开始

| 里程碑 | 内容 |
|---|---|
| M1 | Playwright 抓单 + 分类 + 过滤 + 导出审核表 A |
| M2 | 读回审核表 A + 匹配达人（含 7 日去重 + 加权随机）+ 导出审核表 B |
| M3 | Playwright 执行邀请（含切地区）+ 回写结果 |
| M4 | 团队使用：日志清晰、错误恢复、运行说明 |
| M5 | 扩展：新增筛选维度、LLM 兜底分类、可选 Web UI |

---

## 7. 恢复工作 · 给新会话的开场白

新会话在本项目根目录启动后，告诉它：

> 继续 M0。先读 `CLAUDE.md` 看现状，然后从 `src/tiktok_auto/models.py` 开始，按 §6 "未完成" 清单往下做。每完成一个文件就用 TodoWrite 更新进度。M0 验收是 `uv sync && uv run tiktok --help` 跑通。

---

## 8. 重要 Gotchas

### 8.1 uv 安装后 PATH 需要重开 PowerShell
`uv` 装在 `C:\Users\<user>\.local\bin\`。装完**关掉当前 PowerShell 重开**才能识别 `uv` 命令。

### 8.2 VS Code Python 解释器
`uv sync` 会在项目根创建 `.venv\`。VS Code 通常自动识别；如果没识别，按 `Ctrl+Shift+P` → "Python: Select Interpreter" → 选 `.\.venv\Scripts\python.exe`。

### 8.3 不要 commit 数据
`data/creators.xlsx`、`data/history.sqlite`、`data/orders/`、`data/reviews/` 都在 `.gitignore`。这些是团队成员的私有数据。

### 8.4 git 还没 init
本项目尚未 `git init`。等 M0 基本完成、用户认为骨架稳定时再 init + first commit。**不要主动 init**，让用户决定时机。

### 8.5 跨平台路径
代码里所有路径用 `pathlib.Path` + `config/runtime.yaml` 中的相对路径。**不要硬编码** `C:\` 或 `/mnt/c/`。

### 8.6 Playwright 安装在 M1
M0 不需要 Playwright。M1 开始才 `uv add playwright && uv run playwright install chromium`。装浏览器要几百 MB，提前告知用户。

### 8.7 和 Field_MVP 区分
本项目是 **Python**，Field_MVP 是 **TypeScript/React**。两者：
- 不同盘（C: vs WSL home）
- 不同语言栈
- 不同的 Claude Code memory 目录（按工作目录隔离）

**绝不**把 Field 的 CLAUDE.md 规则（custom Select.tsx、macOS visual system 等）应用到本项目——那些是 React 项目的规则。

### 8.8 中文处理
TikTok One 的商单标题/品牌名经常是中文。`config/categories.yaml` 里关键词混合中英文是**预期行为**，不要"修正"成全英文。

---

## 9. 当前会话的对话摘要（给新会话作背景）

- 用户在 WSL 里运行 Claude Code 帮 Field_MVP 时，提出做这个新工具。
- 经过几轮 Q&A 锁定上述决策（三段式 + 两道审核 / 邀请数 = 需求数 / 规则分类 / least_recent 随机 / 7 日去重）。
- 用户在 Windows 上装好 uv 0.11.16，建好 `C:\projects\tiktok-one-auto`。
- 上一会话写完 §6 已完成清单后，用户切换到 VS Code 打开本目录继续。
