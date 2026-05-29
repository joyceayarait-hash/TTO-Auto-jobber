# CLAUDE.md — TikTok One Auto

本文件供 Claude Code（claude.ai/code）在本项目目录下工作时阅读。新会话会自动加载本文件作为 context。

---

## 1. 项目是什么

TikTok One 接单半自动化工具。**五段式管线 + 一道人工审核闸门**:让团队在 Windows 上把"抓取 → 人工 Y/N → 工具自动接受+拒绝 → 自动收集完整信息 → 同步到自己跟踪表 → 自动匹配并邀请达人"这个每日重复流程自动化,**但接单决策保留人工**。

```
[准备] 用户登录好 TikTok One(网络代理用户自己处理)
   ↓
[1·recon] uv run tiktok scrape
   抓"等待回复"tab → 翻译 → AI 分类(中文枚举) → JSON
   ↓
[2·review] uv run tiktok make-review
   生成轻量审核表 Excel
   ↓
[人工] Excel 填 accept 列(Y 接 / N 拒 / 空跳过)
   ↓
[3·process] uv run tiktok process {reviewed.xlsx} --confirm
   逐单点接受/拒绝 → 切合作 tab → 抓项目ID + region + 完整字段 → 收集表(按月)
   ↓
[4·fill] uv run tiktok fill --tracking xxx.xlsx --confirm           (M5)
   读 M3 收集表 → 原地写进你自己的跟踪表(保留公式 / 状态 / 手填列)
   ↓
[5·invite] uv run tiktok invite --confirm                            (M4)
   今日已接项目 → 按 AI 类别 → 美区达人池里挑 → Playwright 自动点"邀请"
```

> ⚠️ **接单不可逆**。`tiktok process` 默认 dry-run,加 `--confirm` 才真执行。
> ⚠️ **填表不可逆但有保险**。`tiktok fill` 默认 dry-run;`--confirm` 前自动备份原表到 `data/tracking-backups/`。
> ⚠️ **邀请会消耗项目名额**。`tiktok invite` 默认 dry-run(出每日报告 xlsx 让你过目),`--confirm` 才真发邀请。

技术栈:Python 3.11+ / uv / Playwright(persistent context, headed) / pandas + openpyxl / SQLite / Click + Rich / deep-translator / anthropic(Claude API,可选) / openai(DeepSeek 兼容,主用)。

未来(M6+):GUI 桌面应用(PyWebView)+ 自动更新分发。

---

## 2. 严格规则(不要违反)

1. **跟 Field_MVP 严格隔离。** Field_MVP 在 `/home/jiarubat/projects/Field_MVP/`(WSL 文件系统),本项目在 `C:\projects\tiktok-one-auto\`(Windows 文件系统)。**绝不**引用、读取或修改 Field_MVP 的文件,绝不复用其代码。两者只是同一个用户的两个不相关项目。
2. **接单动作必须经过人工审核。** 即便后续做了"一键执行"功能,也**不许**跳过审核闸门(Excel 里 accept=Y 的行才会被自动接)。
3. **代码标识符用英文**(文件名 / 函数 / 变量 / 类型)。文档、CLI 输出、配置值(如分类关键词)可以中文,因为对应的是真业务数据。
4. **uv 是唯一环境管理工具**。不要建议 `pip install`、`python -m venv`、`conda` 等。所有命令都是 `uv add ...` / `uv run ...` / `uv sync`。
5. **质量门**:`uv run ruff check .` 和 `uv run pytest`(如有测试)必须通过才能算完成。
6. **达人库 / SQLite 历史 / 抓取快照 / Playwright profile / API key / DevTools 抓的 HTML 永远不入 git**(已在 `.gitignore`)。
7. **业务逻辑零 CLI 依赖。** 业务函数(scrape/translate/classify/accept/...) 不许 `click.echo`、`console.print`、`input()`。需要进度反馈用 `on_progress: Callable[[str], None]` 回调;需要等待用户用回调通知"等待事件"。**理由**:M4 加 GUI 时,业务函数原样复用,GUI 是新入口而不是重写。
8. **路径绝对化。** 不依赖 cwd,统一从 `paths.project_root()` 推导。**理由**:GUI 应用启动时 cwd 可能在任何地方。
9. **配置即数据。** 不硬编码 selector / URL / 模型名 / API key,全部进 yaml(或 secrets.yaml)。

---

## 3. 架构决策(已锁定,改动前请先用户确认)

- **一个 CLI 三个核心命令**:`scrape` / `make-review` / `accept`,Excel 在中间传递。每段都能独立跑。
- **只有一道人工闸门**:审核表(决定接不接)。原计划的"审核表 B 决定达人"挪到 M4+。
- **7 日同名去重**:`data/history.sqlite` 的 `assignments` 表按 `project_name`(不是 project_id,因为 ID 接受前不可见)查窗口。审核表显示"7日同名次数"列让人工参考。
- **分类**:**主用 AI**(Claude API,可切 DeepSeek)。`config/categories.yaml` 关键词规则只作 AI 失败时兜底。Prompt 模板放 `config/prompts/classify.txt`,易迭代不动代码。
- **AI Provider 抽象**:`src/tiktok_auto/llm/base.py` 定义 Provider 接口,`claude_provider.py` / `deepseek_provider.py` 实现;`runtime.yaml` 的 `llm.provider` 切换。
- **成本追踪**:每次 LLM 调用 append `data/llm-cost.jsonl`(timestamp / provider / model / input_tokens / output_tokens / usd)。
- **翻译**:`deep-translator` 调免费 Google web 端,SQLite 缓存(同 hash 不重复调)。**不**追求精确,只为人工审核时快速理解。**收集表保留原页面语言,翻译只用于审核表**。
- **scheme Y'(M3 关键)**:auto-accept 完后切合作 tab → 点更新时间排序新→旧 → 取前 K×2 行(K = 实际成功接的数)→ 按 `project_name + 接受顺序` 双重校验配对 → 行内已含 12 位项目ID,直接抠。
- **auto-accept 安全网**:默认 dry-run(只打印列表退出),`--confirm` 才真执行;执行前再 enter 一次。每单间隔 2-5s 随机。误接可接受但要避免失误。
- **持久化 Chromium profile**:`data/.playwright-profile/`,首次手动登录后 cookies 保存,后续免登录。**反爬友好**(等同真实 Chrome 用户)。
- **CLI 现在,GUI 后续**:M1-M3.5 是 CLI;M4 用 PyWebView 或类似套 GUI,业务逻辑零改动。
- **分发**:M3.5 出 `install.bat`/`update.bat`(winget 装 Python + uv + Chromium 一条龙);M4 出 PyInstaller 单文件 .exe + 自动检测 GitHub Release 更新。
- **代码托管**:GitHub private repo。

---

## 4. 数据模型(M1 起逐步落地)

```
Order(scrape 阶段)
  order_id          # 内部 hash,scrape 时根据 project_name+brand+timestamp 生成
  project_id        # ⚠️ 接受前为 None;接受后从合作 tab 行内拿到
  project_name      # TikTok 页面"项目名称",7 日去重的键
  brand
  description       # 原文(英文/对应区域语言)
  description_zh    # deep-translator 译文,仅审核表用
  country / language
  tiktok_creator_category  # 页面"达人类别"(参考,不可靠)
  solution_type     # 页面"解决方案类型"
  required_creators # 页面"项目名额"
  time_remaining    # 页面剩余时间(如 "22h" / "In 2d 23h")
  ai_category       # AI 分类结果(中文枚举):游戏 / 生活/工具 / 探店 / 带货 / 评测 / 其他
  ai_reason         # AI 给的简短理由(一两句)
  ai_confidence     # 0.0-1.0
  raw               # 整页 label-value dict,保留以防漏字段

Creator (M4+ 才用)
  creator_id / handle / display_name / category / region / active / notes

Assignment (history.sqlite)
  id (autoincrement)
  project_name      # M2 去重用
  project_id        # 接受后填入
  accepted_at       # ISO 时间戳
  order_id          # 关联到当时 scrape 的 order_id
  creator_id        # M4+ 才填,暂为 NULL
  status            # accepted / failed / pending_creator_assignment
```

---

## 5. 目录结构

```
C:\projects\tiktok-one-auto\
├── CLAUDE.md
├── README.md
├── pyproject.toml
├── uv.lock
├── .gitignore
├── .gitattributes        # 锁行尾 LF
├── scripts/              # M3.5 加
│   ├── install.bat
│   ├── update.bat
│   └── run.bat
├── config/
│   ├── runtime.yaml      # 路径 / 超时 / scrape selector / llm / translate
│   ├── categories.yaml   # AI 失败时兜底的关键词规则
│   ├── filters.yaml      # 审核表辅助过滤维度(不强制)
│   ├── prompts/
│   │   └── classify.txt  # LLM 分类 prompt 模板
│   └── secrets.yaml      # API key(.gitignore,本地手填)
├── data/                 # 全部 gitignore
│   ├── creators.xlsx     # M4+ 才用
│   ├── orders/           # M1 scrape 输出 JSON
│   ├── reviews/          # M2 审核表
│   ├── accepted/         # M3 收集表(按月一张,23 列含 region)
│   ├── tracking-backups/ # M5 fill 前自动备份用户跟踪表
│   ├── history.sqlite    # M2/M3 去重 + 历史
│   ├── llm-cost.jsonl    # M1 起,每次 LLM 调用一行
│   ├── translate-cache.sqlite # M1 起,翻译缓存
│   ├── .devtools-snapshots/   # 临时 HTML 调试快照
│   └── .playwright-profile/   # 持久化 Chromium 用户数据
├── src/tiktok_auto/
│   ├── __init__.py
│   ├── cli.py            # Click,薄壳:参数翻译 + 进度回调
│   ├── paths.py          # project_root() / config_path() / data_path()
│   ├── config.py         # load_runtime_config + secrets 合并 + 校验
│   ├── models.py         # Order / Creator / Assignment dataclass
│   ├── history.py        # SQLite(同名 7 日去重 + 接受历史)
│   ├── io_excel.py       # 审核表 / 收集表读写
│   ├── translate.py      # deep-translator + SQLite 缓存
│   ├── scrape/
│   │   ├── browser.py    # launch_persistent_context + 登录等待回调
│   │   ├── extract.py    # 通用 label-value 提取(纯函数)
│   │   ├── recon.py      # 等待回复 tab 逐行展开抓
│   │   └── accept.py     # auto-accept + 合作 tab 二次抓
│   └── llm/
│       ├── base.py       # Provider 接口
│       ├── claude_provider.py
│       ├── deepseek_provider.py
│       ├── classify.py   # prompt 装填 + 调用 + 解析
│       └── cost.py       # jsonl append + 查询
├── tests/
└── logs/
```

---

## 6. 进度状态

### 已完成
- **M0 · 骨架** ✅
- **M1 · Recon Scrape** ✅ — `scrape/recon.py` 抓"等待回复"tab + translate + classify;`tiktok scrape`
- **M2 · Review Sheet** ✅ — `io_excel.write_review_sheet` + 7 日同名计数;`tiktok make-review`
- **M3 · Auto-Accept + 拒绝 + 合作 Tab 收集** ✅ — `scrape/accept.py` process_decisions(Y 接 + N 拒一站式);收集表 23 列含 region
- **M3.5 · 分发就绪** ✅ — `scripts/install.bat` / `update.bat` / `run.bat`(6 项菜单)
- **M5 · 跟踪表自动填表** ✅ — `io_excel.fill_tracking_sheet`(原地写入,保留公式/手填列,强制备份);`tiktok fill`
- **类别中文化** ✅ — LLM 直出 `游戏 / 生活/工具 / 探店 / 带货 / 评测 / 其他`
- **M4 · 自动邀请达人** ✅(M4.1-M4.4 完成,M4.5 联调 pending) — `match.py` 纯函数(load_creator_pool + plan_invites + 二段 fallback);`scrape/invite.py` Playwright 邀请流(3 状态识别);`tiktok invite`(默认 dry-run + 每日报告 xlsx)。**首次真实运行可能需要微调 selector**(合作 tab 打开抽屉的按钮 selector 暂未抓快照,留了 fallback 询问用户手点)。
- **翻译链 fallback** ✅ — Google → LLM(自动检测源语言) → 原文。GFW 屏蔽 Google 翻译时,LLM 用 deepseek-v4-flash(便宜 1/4)兜底翻译,描述送给分类 LLM 不再为空。`translate.chained_translate` + `translate.LLMTranslator`。
- **多区域 scrape / process / invite** ✅ — `scrape.regions:` 3 区(美区/欧洲/其他)一次跑完。一次登录,自动 page.goto 切区。review xlsx 多一列 `region`(slug 如 `us_ttp`),process 按这列分组循环 URL;invite 按 `InvitePlan.region_slug` 分组循环。`scrape/regions.py` 共享 helper(parse_region_slug / resolve_region_urls / slug_index)。老 review xlsx 没 region 列时回落到第一个区(back-compat)。

### 待开工
- **M4.5 · 联调验证**:真页面跑一遍,确认"邀请达人"trigger selector,修任何 NLB 边角问题
- GUI 桌面应用 + 自动更新(M6+)
- 多账号 / TikTok One 反爬升级 / LLM A/B 测试

---

## 7. 恢复工作 · 给新会话的开场白

新会话在本项目根目录启动后,告诉它:

> 继续按 `/home/jiarubat/.claude/plans/toasty-purring-wren.md` 推进。先读 CLAUDE.md §6 进度,从"待开工"清单(目前是 M4)依次往下走。每完成一个 commit 就 (1) 跑 `uv run pytest && uv run ruff check .` (2) 用 TodoWrite 更新进度 (3) 让我 git commit 后再开下一步。

---

## 8. 重要 Gotchas

### 8.1 uv 安装后 PATH 需要重开 PowerShell
`uv` 装在 `C:\Users\<user>\.local\bin\`。装完**关掉当前 PowerShell 重开**才能识别 `uv` 命令。

### 8.2 VS Code Python 解释器
`uv sync` 会在项目根创建 `.venv\`。VS Code 通常自动识别;如果没识别,按 `Ctrl+Shift+P` → "Python: Select Interpreter" → 选 `.\.venv\Scripts\python.exe`。

### 8.3 不要 commit 数据 / 凭证 / 快照
`data/creators.xlsx`、`data/history.sqlite`、`data/orders/`、`data/reviews/`、`data/accepted/`、`data/llm-cost.jsonl`、`data/translate-cache.sqlite`、`data/.playwright-profile/`、`data/.devtools-snapshots/`、`config/secrets.yaml` 都在 `.gitignore`。这些是用户私有数据,**绝不**主动 `git add` 单文件。

### 8.4 git 操作由用户来做
用户的 IT 习惯尚在熟悉中。**不要主动** `git init` / `git commit` / `git push`;**给用户清晰的 PowerShell 指令让 ta 自己跑**,出问题用户会贴回来。曾经出过 "在 `C:\Users\jiaru` 误 init" 的事故,要预防 — 给指令时**第一行必须 `cd C:\projects\tiktok-one-auto`** 且醒目。

### 8.5 跨平台路径
代码里所有路径用 `pathlib.Path` + `paths.project_root()` + `config/runtime.yaml` 里的相对路径。**绝不**硬编码 `C:\` 或 `/mnt/c/`。

### 8.6 Playwright Chromium 已装,headed 模式
M0a 已 `uv add playwright && uv run playwright install chromium`(181 MB 下完)。M1 起 scrape 都是 headed,headless 不要尝试 — TikTok 反爬。

### 8.7 跟 Field_MVP 区隔
Field 是 TypeScript/React,本项目是 Python。**绝不**把 Field 的 CLAUDE.md 规则(custom Select.tsx、macOS visual system 等)拿来用 — 那是 React 项目的规则。Field 的 Claude Code memory 跟本项目隔离(工作目录不同就隔离了)。

### 8.8 中文是预期数据
TikTok One 的项目名 / 品牌 / 描述常含中文(或中英混)。`config/categories.yaml` 里关键词混中英是**预期行为**,不要"修正"成全英。

### 8.9 项目ID 接受后才有
TikTok One 在"等待回复"tab 不显示项目ID(它本身的 12 位 ID,如 `7644097097532424205`),只有接受后切到"合作"tab 才能在行内看到。**M1 scrape 阶段 Order.project_id 为 None,M3 接受后才填入**。所以 7 日去重用 `project_name` 不用 ID。

### 8.10 业务逻辑里禁止 print / input
新架构原则 #7。如果你在 `scrape/` / `llm/` / `translate.py` 等业务模块里写 `print()` 或 `input()`,M4 加 GUI 时就会被打死。需要交互或反馈用 callback,CLI 层负责接住打印或弹 input。

### 8.11 TikTok One 代理用户负责
TikTok One 在国内需要代理,**用户自己开梯子**,代码不需要任何代理配置。

### 8.12 接单不可逆
`tiktok accept` 是高危命令,**默认 dry-run**(打印列表退出),`--confirm` 才真执行,执行前还要 enter 一次。每单间隔 2-5s。误接可接受但要避免失误。

### 8.13 同名项目可以有不同 ID
"同品牌-同项目名-不同 ID = 不同项目,不冲突"。所以 scrape 阶段去重看 `project_name`,接受后看 `project_id`(不同 ID 是不同记录入 assignments)。

### 8.14 ai_category 是中文枚举
`config/prompts/classify.txt` 强制 LLM 输出 6 个中文值之一:`游戏 / 生活/工具 / 探店 / 带货 / 评测 / 其他`。下游(审核表、收集表、用户跟踪表)原样透传中文。不要在代码里写 `if ai_category == "game"` 这种英文 key 判断 — 测试和真实数据都已切到中文。

### 8.15 M3 收集表有 region 列(用于拼 M5 项目URL)
`COLLECTION_COLUMNS` 第 4 列 `region` 是从合作 tab 行内项目链接 `?region=us_ttp` 抠出来的。老 M3 数据(2026-05-28 之前抓的)没有这列,M5 fill 会用 `tracking.default_region`(us_ttp)兜底 + warning。

### 8.16 M4 达人池实际形态(跟早期 plan 不一样)
用户的 `data/creators.xlsx` 是按地区分 sheet(美区/法区/英国/印尼/德国/日本/越南),还混了几个项目追踪 sheet(文女士/XLD/GJ)。M4 loader 只读 `runtime.yaml.invite.creator_sheets` 列出的 sheet,其他忽略。垂类字段大小写 + 后缀 + 分隔符不统一(`游戏类 / App类/游戏类 / APP类/游戏类 / 游戏应用类`),`match.normalize_category_tags` 负责清洗成 token set。**156 个美区达人中只有 85 个有"游戏"标签、56 个"生活"** — 别的地区数据稀薄,基本都靠 fallback。

### 8.17 M4 邀请规则锁
用户决策:**只有 `游戏` 和 `生活/工具` 两个 AI 类别有"精准匹配"**(在 `runtime.yaml.invite.ai_to_preferred_tags`),其他 4 个(带货/探店/评测/其他)**留空走 fallback**(`fallback_to_any: true` 从同区池里随便挑凑名额)。当前**美区独大**,其他地区项目可能因池空而被工具 skip 写到报告里让用户手工处理。

### 8.18 M4 邀请抽屉的 3 种行尾状态
合作 tab 项目的"邀请达人"抽屉里,每行最右一列的 `<ks-link-1-1-1b>` 有 3 种状态:
- 文本 `邀请`、无 `aria-disabled` → 可点
- 文本 `邀请`、`aria-disabled="true"` → 显示但不可点(价格不匹配 / 该达人满了等),tool skip 记 `creator_disabled`
- 文本 `已邀请`、`aria-disabled="true"` → 已邀请,tool skip 记 `creator_already_invited`

**抽屉打开按钮的 selector 在 invite-flow-snapshots 里没抓到**,M4.4 留了 fallback 询问用户手点。M4.5 联调时拿到真页面 selector 后写死。

### 8.19 M5 跟踪表填表规则
- 跟踪表 column_map 在 `runtime.yaml.tracking.column_map`,key = 用户表的列名,value = M3 收集表列名或 `@date_only:<col>` / `@project_url` 标记
- **不在 column_map 里的列绝对不动** — 保护用户手填的"操作人 / 分配达人 / 状态 / 备注"等
- update 时:collection 值非空才覆盖;空值不覆盖(防误清)
- add 时(新项目ID):直接追加到末尾,按 column_map 填值,其他列留空
- 写入前强制备份原表到 `data/tracking-backups/{name}.{YYYYMMDD-HHMMSS}.bak.xlsx`;备份失败则整个 fill abort
- Excel 打开原表时写入会 PermissionError → 友好提示让用户关 Excel 再跑,备份保留
