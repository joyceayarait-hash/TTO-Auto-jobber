# TikTok One Auto

TikTok One 商单半自动化处理流水线。

## 使用流程（三段式 · 两道人工审核）

```
[准备] 你登录好 TikTok One
   ↓
[1·抓取]  uv run tiktok scrape          → 导出 审核表A.xlsx
   ↓
[人工 A]  在 Excel 中 accept 列填 Y/N
   ↓
[2·匹配]  uv run tiktok match 审核表A.xlsx → 导出 审核表B.xlsx
   ↓
[人工 B]  在 Excel 中确认达人分配
   ↓
[3·执行]  uv run tiktok invite 审核表B.xlsx → 自动发邀请
```

## 项目结构

```
config/        可编辑的规则文件（筛选/分类/运行参数）
data/          达人库、商单快照、审核表、历史库（本地私有，不入 git）
src/           代码
logs/          运行日志
```

## 安装

```powershell
# 在项目根目录执行
uv sync
```

## M0 已实现

- 项目骨架 + 配置文件模板
- 达人库 Excel loader
- SQLite 历史库（记录 项目 × 达人 × 时间，用于 7 日去重）
- CLI 命令骨架（scrape / match / invite 均为 stub）

下一步（M1）：Playwright 抓取商单 + 分类 + 过滤 + 导出审核表 A。
