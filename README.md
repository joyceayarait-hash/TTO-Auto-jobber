# TikTok One Auto

TikTok One 接单半自动化工具。**抓取 → AI 分类 → 你审 → 自动接受/拒绝 → 自动收集详情**。

---

## 同事使用指南(零命令行)

### 第一次装(每台机器只做一遍)

1. 从共享盘下载/git clone 整个项目文件夹到 `C:\projects\tiktok-one-auto`
2. 双击 `scripts\install.bat`,等到弹"DONE"
   - 期间会装 Python 3.12、uv、Chromium 浏览器(~200MB,慢一点很正常)
   - 全程基本不用点
3. 把 DeepSeek API key 配进 `config\secrets.yaml`(没有就新建):
   ```yaml
   llm:
     deepseek:
       api_key: sk-你的真实key
   ```
4. (可选)在浏览器登录 TikTok One,确保你能正常访问

### 日常使用

双击 `scripts\run.bat`,出现菜单:

```
1. Scrape pending orders    抓取待回复项目 + AI 分类
2. Make review sheet        生成审核 Excel
3. Process decisions        执行 Y 接受 + N 拒绝
4. Show today's LLM cost    查今日 AI 花了多少
5. Clean stuck browser      清理上次没关掉的浏览器
6. Fill tracking sheet      把接到的单同步进你的跟踪表(M5)
7. Invite creators          今日接的项目自动邀请达人(M4)
```

**典型流程**:
1. 菜单选 `1` → 浏览器自动开,你登录 + 切到"管理→项目→邀请→等待回复" → 按 Enter
2. 菜单选 `2` → 自动生成 `data\reviews\xxx-review.xlsx`
3. 打开那个 Excel,在 `accept` 列填 `Y`(接) 或 `N`(拒),空着 = 跳过
4. 菜单选 `3` → 输入刚才那个 xlsx 文件名 → 先看 dry-run 列表 → 输入 `y` 确认 → 工具自动到 TikTok 上点接受/拒绝
5. **(可选)菜单选 `6`** → 输入你自己的跟踪表完整路径 → 先看 dry-run(几行更新/几行新增) → 输入 `y` 确认 → 工具原地写进你的表(自动备份到 `data\tracking-backups\`)
6. **(可选)菜单选 `7`** → 工具自动按今日已接项目 + AI 类别 → 从 `data\creators.xlsx` 池里挑达人 → 出 dry-run 报告 `data\invite-reports\{日期}-invite.xlsx` → 满意了输入 `y` 确认 → 自动到 TikTok 上点"邀请"

**接受的项目会自动追加到 `data\accepted\{月}-accepted.xlsx`**(完整 23 个字段)。
**跟踪表填表规则**:工具只动 `runtime.yaml.tracking.column_map` 里列出的列;`操作人 / 分配达人 / 分配达人操作人` 等手填列绝对不碰。

### 升级到新版本

双击 `scripts\update.bat`,等"Update complete"即可。等同于 `git pull && uv sync`。

### 卡住了

- 浏览器没关:菜单 `5` 清理残留进程
- 报错:把错误信息发开发者(包括 `data\.devtools-snapshots\` 里如果有新 HTML 文件)
- API key 不工作:确认 `config\secrets.yaml` 格式正确(冒号后有空格、2 空格缩进、UTF-8 编码)

---

## 开发者参考

技术栈:Python 3.11+ · uv · Playwright(headed Chromium) · pandas+openpyxl · SQLite · Click+Rich · deep-translator · anthropic / openai(DeepSeek 兼容).

### 项目结构

```
config/
├── runtime.yaml       路径、超时、scrape selector、llm、translate 参数
├── categories.yaml    分类兜底关键词
├── filters.yaml       过滤规则
├── prompts/
│   └── classify.txt   LLM 分类 prompt 模板(可热改不动代码)
└── secrets.yaml       API key(本地新建,.gitignored)
data/                  抓取结果、审核表、收集表、历史库、profile —— 全部 .gitignored
src/tiktok_auto/       业务代码
scripts/               install.bat / update.bat / run.bat
tests/                 pytest
```

### 命令清单

```powershell
uv run tiktok scrape [--limit N] [--skip-llm]   # 抓 + 翻译 + AI 分类
uv run tiktok make-review [orders.json]          # 生成审核表
uv run tiktok process reviewed.xlsx [--confirm]  # 执行决策
uv run tiktok cost                               # 今日 AI 花费
uv run tiktok init-db                            # 初始化 SQLite
uv run tiktok init-creators-template             # 生成达人库模板(M4+)
```

### 测试

```powershell
uv run pytest -q
uv run ruff check .
```

### 切换 LLM 后端

`config/runtime.yaml` 改一行 `llm.provider: claude` ↔ `deepseek`,key 放对应节即可,代码不动。
