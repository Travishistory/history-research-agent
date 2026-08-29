# 史料库数据库结构与配置

本技能对接一个**本地 SQLite 史料档案库**。数据库结构完全可配置，下面说明
默认约定、配置方式，以及如何适配你自己的库。

## 1. 默认约定（兼容原脚本）

原脚本假定存在如下表（以「煤碳史料库」为例）：

```sql
CREATE TABLE historical_cards (
    fond_id         TEXT,    -- 全宗/来源编号
    historical_year TEXT,    -- 年份
    filename        TEXT,    -- 档案文件名
    summary         TEXT,    -- 摘要（用于检索匹配 + 正文展示）
    tags            TEXT     -- 标签（用于检索匹配）
);
```

对应脚本默认值：
- `--table historical_cards`
- `--search-cols summary,tags`（LIKE 模糊匹配）
- `--result-cols fond_id,historical_year,filename,summary`
- `--label-cols fond_id,historical_year,filename`（构成「来源:」标签）

## 2. 适配任意 SQLite 史料库

先检视库结构，确定列名：

```bash
python scripts/research_workflow.py --db <路径> --inspect
```

然后按实际列名覆盖参数：

| 参数 | 作用 | 示例 |
|------|------|------|
| `--table` | 档案表名 | `--table archives` |
| `--search-cols` | 参与模糊匹配的列 | `--search-cols content,title` |
| `--result-cols` | 检索结果展示的列 | `--result-cols year,title,content` |
| `--label-cols` | 构造出处标签的列 | `--label-cols archive_no,year` |

> 建议：`search-cols` 选包含关键词/主题的文本列；
> `result-cols` 选「能还原出处 + 正文」的列；
> `label-cols` 选用于标注来源的标识列。

## 3. 环境变量（避免每次传参）

| 变量 | 说明 | 默认 |
|------|------|------|
| `HRA_API_KEY` | API Key（优先级高于 `DEEPSEEK_API_KEY`） | — |
| `DEEPSEEK_API_KEY` | 兼容原脚本的 Key 变量 | — |
| `HRA_BASE_URL` | OpenAI 兼容接口地址 | `https://api.deepseek.com` |
| `HRA_MODEL` | 主模型名 | `deepseek-chat` |
| `HRA_REASONER_MODEL` | 第 1 步推理模型 | 同 `HRA_MODEL` |
| `HRA_FINAL_MODEL` | 第 3 步撰写模型 | 同 `HRA_MODEL` |
| `HRA_DB_PATH` | 史料库路径 | — |

## 4. 离线 / 测试模式

- `--inspect`：仅打印表结构，不调用模型。
- `--keywords-list kw1,kw2`：手动指定检索词，跳过第 1 步 AI 侦察，
  便于在没配 API Key 时验证检索逻辑。
- `--dry-run`：执行检索并打印补充材料，**不**调用模型撰写长编，
  用于校验 `--table/--search-cols/--result-cols` 是否配置正确。

示例（无需 API Key 校验检索）：

```bash
python scripts/research_workflow.py \
  --db meitan.db --keywords-list "水稻,遵义专署" --dry-run
```

## 5. 典型调用

```bash
export HRA_API_KEY="sk-xxxx"
python scripts/research_workflow.py \
  --db "F:/已整理/meitan_historical_cards.db" \
  --materials-file 初始材料.txt \
  --output 长编.md
```
