---
name: history-research-agent
description: "一个史学史料长编自动研究工作流。当需要从一份初始史料出发，借助大模型识别叙事缺口、自动提取检索词，并去本地 SQLite 史料档案库检索补充材料，最终融合新旧史料编纂出带出处的史料长编时使用。适用于历史研究、档案整理、地方志或厂志或家族史编纂等场景。默认使用 DeepSeek（OpenAI 兼容），数据库表结构可配置。"
agent_created: true
---

# History Research Agent（史料长编自动研究工作流）

## Overview

将用户的初始史料转换为一份逻辑严密、标注出处的史料长编。工作流分三步：

1. **AI 侦察**：让大模型阅读初始史料，识别被忽略的背景线索，输出 3 个高针对性检索词（JSON）。
2. **工具检索**：用这些检索词去本地 SQLite 史料库做 LIKE 模糊匹配，捞取补充档案。
3. **缝合撰写**：融合「已有材料 + 补充材料」，按时间线编纂史料长编，并以 `{材料X: 文件名}` 标注出处。

脚本位于 `scripts/research_workflow.py`，数据库结构与模型均可配置（详见 `references/db_schema.md`）。

## When to Use

- 用户想基于一份/几份史料，自动补全叙事空白、挖掘关联档案。
- 用户在做历史研究、档案整理、地方志/厂志/家族史/口述史编纂。
- 用户已有一个本地 SQLite 史料库（任意表结构），希望用 AI + 检索增强的方式写长编。
- 触发语示例：「用这份材料去我史料库里找相关的，写个长编」「帮我补全这段历史的背景材料」。

## Workflow

### Step -1 — OCR 前预分类（推荐，处理扫描文章/书籍 PDF 时先走这步）

对待 OCR 的 PDF 先用 `pdf-inspector`「分诊」：毫秒级判定
TextBased / Scanned / ImageBased / Mixed，文字页直接本地提取 Markdown，
只有真正需要 OCR 的页面才渲染送视觉模型，最后写入 SQLite `pdf_documents` 表
（结构与本技能检索兼容）。

```bash
# 仅预分类（无需任何 API Key）
python scripts/ocr_pipeline.py <pdf或目录> --recursive --classify-only

# 全流程：预分类 + LLM 内容分类(文章/书籍/…) + 视觉模型 OCR + 入库
export HRA_API_KEY="sk-xxxx"                       # DeepSeek，用于内容分类
export HRA_VISION_MODEL="qwen-vl-max"              # 任意 OpenAI 兼容视觉模型
export HRA_VISION_API_KEY="sk-xxxx"
python scripts/ocr_pipeline.py "F:/已整理" --recursive --db "F:/已整理/meitan_historical_cards.db" \
       --out-dir "F:/已整理/ocr输出"
```

单文件轻量分类（不调用 Python，纯 Node）：

```bash
node scripts/classify_pdf.js --extract --out <输出目录> <pdf或目录>
```

依赖：`npm install @firecrawl/pdf-inspector`（技能目录已装好）。
OCR 页渲染用 `pymupdf`。入库表为 `pdf_documents`，
检索命令见 `ocr_pipeline.py` 文件头注释。

### Step 0 — 确定数据库结构与配置（首次或库变更时）

若尚不清楚库的表名与列，运行检视：

```bash
python scripts/research_workflow.py --db <史料库路径> --inspect
```

根据输出的列，确定：
- 档案表名 → `--table`
- 参与检索匹配的列 → `--search-cols`（通常是摘要/正文/标签类文本列）
- 结果展示列 → `--result-cols`
- 出处标签列 → `--label-cols`

若用户沿用原「煤碳史料库」结构，可全部使用默认值，无需指定上述参数。

### Step 1 — 准备初始史料

收集用户提供的初始材料，存为文本文件或直接作为 `--materials` 字符串。

### Step 2 — 运行工作流

最小调用（默认 DeepSeek + 默认表结构）：

```bash
export HRA_API_KEY="sk-xxxx"          # 或 DEEPSEEK_API_KEY
python scripts/research_workflow.py \
  --db "F:/已整理/meitan_historical_cards.db" \
  --materials-file 初始材料.txt \
  --output 长编.md
```

适配自定义库：

```bash
python scripts/research_workflow.py \
  --db my_archives.db --table archives \
  --search-cols content,title \
  --result-cols year,title,content \
  --label-cols archive_no,year \
  --materials-file 初始材料.txt --output 长编.md
```

切换为其他 OpenAI 兼容模型（如本地 Ollama / 通义 / 智谱）：

```bash
HRA_BASE_URL="https://your-endpoint/v1" HRA_MODEL="your-model" \
python scripts/research_workflow.py --db ... --materials-file ...
```

### Step 3 — 校验与交付

- 运行后可先以 `--dry-run` 确认检索命中合理，再正式生成长编。
- 若最终长编出处标注或叙事深度不足，可要求用户补充 `--keywords` 数量、调整 `--domain`、
  `--output-type`，或增大 `--per-keyword`。
- 用中文交付，并将生成的 `长编.md` 呈现给用户。

## Key Parameters

| 参数 | 默认 | 说明 |
|------|------|------|
| `--db` / `HRA_DB_PATH` | — | SQLite 史料库路径（必填） |
| `--table` | `historical_cards` | 档案表名 |
| `--search-cols` | `summary,tags` | 模糊匹配列 |
| `--result-cols` | `fond_id,historical_year,filename,summary` | 结果展示列 |
| `--label-cols` | `fond_id,historical_year,filename` | 出处标签列 |
| `--keywords` | `3` | AI 提取检索词数量 |
| `--per-keyword` | `3` | 每词最多捞取条数 |
| `--materials` / `--materials-file` | — | 初始史料（二选一） |
| `--domain` | `中国近现代史` | 研究领域（注入提示词） |
| `--output-type` | `史料长编` | 终产物名称（注入提示词） |
| `--model` / `HRA_MODEL` | `deepseek-chat` | 主模型 |
| `--reasoner-model` | 同 model | 仅第 1 步推理模型 |
| `--final-model` | 同 model | 仅第 3 步撰写模型 |
| `--dry-run` | — | 只检索不撰写（校验用） |
| `--inspect` | — | 打印库表结构后退出 |
| `--keywords-list` | — | 手动指定检索词（跳过 AI 侦察，离线测试） |

完整参考与示例见 `references/db_schema.md`。
