# history-research-agent

> A [WorkBuddy](https://www.workbuddy.cn) skill that turns a seed historical source into a fully cited **史料长编** (a chronologically organized source compilation) by having an LLM identify narrative gaps,检索 a local SQLite archive for supplementary material, and synthesizing the two.

English first; 中文说明见下方 [中文](#中文说明).

---

## Abstract

`history-research-agent` is an open-source workflow for digitally assisted historical source compilation (*史料长编*). Given one or a few seed documents, a large language model identifies narrative gaps in the source, generates high-precision retrieval queries, and searches a researcher-controlled **local SQLite archive** for supplementary material. The pipeline then synthesizes seed and retrieved evidence into a time-ordered compilation in which every claim is tagged with its source card (`{材料X: 文件名}`), so that no assertion rests on model-generated content without a citable origin. An optional OCR triage stage ingests scanned PDFs. The database schema and the model are fully configurable — it works against any SQLite table and any OpenAI-compatible endpoint (DeepSeek, Ollama, Qwen, GLM, or a local server). It is intended for digital-history and archival research where **provenance and reproducibility** are first-class concerns.

## What it does

Given one or a few starting documents (e.g. a memoir, a local gazetteer entry, an oral-history transcript), the agent:

1. **AI recon** — asks an LLM to read the seed source and surface the background clues that are *missing* (specific people, crops, policies), then emits 3 high-precision search phrases as JSON.
2. **Tool retrieval** — runs those phrases as `LIKE` fuzzy matches against your **local SQLite archive** and pulls the most relevant cards.
3. **Synthesis** — fuses seed + retrieved material into a time-ordered, academically written source compilation, with every claim tagged as `{材料X: 文件名}`.

An optional **OCR pre-pipeline** lets you triage scanned/PDF sources first: a millisecond PDF "triage" (`pdf-inspector`) decides which pages truly need OCR, extracts the text layer locally, runs optional LLM content-classification, and ingests results into a SQLite table the researcher can then query.

The database schema and the model are **fully configurable** — it ships with defaults for a Chinese modern-history card archive, but works against any SQLite table.

## Features

- Deterministic, citation-first output (no hallucinated sources — every claim points back to a retrieved card).
- Pluggable OpenAI-compatible models (DeepSeek by default; Ollama / Qwen / GLM / local endpoints supported via env vars).
- Offline / dry-run modes for verifying retrieval before spending any tokens.
- OCR triage that skips rendering pages that already have a text layer (cheap + fast).
- Pure-Python core (`openai` only) + a Node triage helper (`@firecrawl/pdf-inspector`).

## Repository structure

```
history-research-agent/
├── SKILL.md                 # Skill definition (WorkBuddy loads this)
├── references/
│   └── db_schema.md         # DB config + env-var reference
├── scripts/
│   ├── research_workflow.py # Steps 1–3: recon → retrieve → synthesize
│   ├── ocr_pipeline.py      # Optional: PDF triage + OCR + ingest
│   └── classify_pdf.js      # Node triage helper (pdf-inspector)
├── package.json
├── LICENSE
└── .gitignore
```

## Installation

This is a WorkBuddy **skill**. Clone it into your skills directory:

```bash
# into your user-level skills folder
git clone https://github.com/Travishistory/history-research-agent.git \
  "$HOME/.workbuddy/skills/history-research-agent"

# Python deps for the research workflow
pip install openai

# Node dep for the optional OCR triage
cd "$HOME/.workbuddy/skills/history-research-agent" && npm install
```

> On Windows, `$HOME/.workbuddy` is usually `C:\Users\<you>\.workbuddy`.

## Quick start

### 1. Research workflow (requires an API key)

```bash
export HRA_API_KEY="sk-xxxx"          # or DEEPSEEK_API_KEY
python scripts/research_workflow.py \
  --db "path/to/meitan_historical_cards.db" \
  --materials-file 初始材料.txt \
  --output 长编.md
```

Adapt to your own archive:

```bash
python scripts/research_workflow.py \
  --db my_archives.db --table archives \
  --search-cols content,title \
  --result-cols year,title,content \
  --label-cols archive_no,year \
  --materials-file 初始材料.txt --output 长编.md
```

Switch to any OpenAI-compatible endpoint (e.g. local Ollama):

```bash
HRA_BASE_URL="https://your-endpoint/v1" HRA_MODEL="your-model" \
python scripts/research_workflow.py --db ... --materials-file ...
```

### 2. OCR pre-pipeline (optional)

```bash
# triage only, no API key needed
python scripts/ocr_pipeline.py "F:/已整理" --recursive --classify-only

# full: classify + LLM content-class + vision OCR + ingest
export HRA_API_KEY="sk-xxxx" HRA_VISION_MODEL="qwen-vl-max" HRA_VISION_API_KEY="sk-xxxx"
python scripts/ocr_pipeline.py "F:/已整理" --recursive \
  --db "F:/已整理/meitan_historical_cards.db" --out-dir "F:/已整理/ocr输出"
```

### 3. Verify before spending tokens

```bash
# print DB schema
python scripts/research_workflow.py --db my.db --inspect

# retrieve only, no synthesis
python scripts/research_workflow.py --db my.db --keywords-list "水稻,遵义专署" --dry-run
```

## Configuration

All configuration is via CLI flags or environment variables. Key env vars:

| Variable | Purpose | Default |
|----------|---------|---------|
| `HRA_API_KEY` | API key (priority over `DEEPSEEK_API_KEY`) | — |
| `DEEPSEEK_API_KEY` | compatible fallback key | — |
| `HRA_BASE_URL` | OpenAI-compatible base URL | `https://api.deepseek.com` |
| `HRA_MODEL` | main model | `deepseek-chat` |
| `HRA_REASONER_MODEL` | step-1 reasoning model | = `HRA_MODEL` |
| `HRA_FINAL_MODEL` | step-3 writing model | = `HRA_MODEL` |
| `HRA_DB_PATH` | archive DB path | — |

Full flag and schema reference: [`references/db_schema.md`](references/db_schema.md).

## Adapting to your own archive

The default table is:

```sql
CREATE TABLE historical_cards (
    fond_id         TEXT,   -- 全宗 / source id
    historical_year TEXT,   -- year
    filename        TEXT,   -- archive filename
    summary         TEXT,   -- summary (retrieval + display)
    tags            TEXT    -- tags (retrieval)
);
```

Run `--inspect` on your DB, then override `--table / --search-cols / --result-cols / --label-cols`. No code changes required.

## License

MIT — see [LICENSE](LICENSE). Free for academic and commercial use; attribution appreciated.

## How to cite

If you use this skill in research, a suggested citation:

```bibtex
@software{history-research-agent,
  author = {Travishistory},
  title  = {history-research-agent: An LLM-assisted workflow for citation-first historical source compilation},
  year   = {2026},
  url    = {https://github.com/Travishistory/history-research-agent}
}
```

---

## 中文说明

本仓库是一个 WorkBuddy **技能（skill）**，用于把零散的初始史料，借助大模型识别叙事缺口、检索本地 SQLite 史料库补充材料，最终融合成一份**标注出处的史料长编**。

### 三步工作流

1. **AI 侦察**：大模型阅读初始史料，输出 3 个高针对性检索词（JSON）。
2. **工具检索**：用检索词对本地 SQLite 史料库做 `LIKE` 模糊匹配，捞取补充档案。
3. **缝合撰写**：按时间线融合新旧史料，以 `{材料X: 文件名}` 标注出处。

### 安装

```bash
git clone https://github.com/Travishistory/history-research-agent.git `
  "$HOME/.workbuddy/skills/history-research-agent"
pip install openai
cd "$HOME/.workbuddy/skills/history-research-agent" && npm install
```

### 快速使用

```bash
export HRA_API_KEY="sk-xxxx"
python scripts/research_workflow.py `
  --db "路径/meitan_historical_cards.db" `
  --materials-file 初始材料.txt --output 长编.md
```

数据库结构、模型均可在 `references/db_schema.md` 中配置，适配你自己的史料库，无需改代码。

### 许可证

MIT（见 [LICENSE](LICENSE)）。
