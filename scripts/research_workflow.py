#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
history-research-agent — 史料长编自动研究工作流

三步工作流:
  1. AI 侦察   : 基于初始史料,提取 N 个高针对性的检索词(JSON)
  2. 工具检索  : 按检索词去本地 SQLite 史料库模糊匹配,捞取补充材料
  3. 缝合撰写  : 融合新旧史料,输出学术长编(Markdown)

数据库结构完全可配置(表名 / 检索列 / 结果列 / 出处标签列),
模型默认 DeepSeek,可通过环境变量改为任意 OpenAI 兼容接口。

依赖: openai (pip install openai)
"""

import argparse
import json
import os
import sqlite3
import sys


# --------------------------------------------------------------------------- #
# 配置解析
# --------------------------------------------------------------------------- #
def build_parser():
    p = argparse.ArgumentParser(
        description="史料长编自动研究 Agent 工作流",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    # —— 模型 / API ——
    p.add_argument("--api-key", help="API Key(也可设环境变量 HRA_API_KEY / DEEPSEEK_API_KEY)")
    p.add_argument("--base-url", default=os.environ.get("HRA_BASE_URL", "https://api.deepseek.com"),
                   help="OpenAI 兼容 base_url(默认 DeepSeek)")
    p.add_argument("--model", default=os.environ.get("HRA_MODEL", "deepseek-chat"),
                   help="主模型(用于提取检索词与撰写长编,默认 deepseek-chat)")
    p.add_argument("--reasoner-model", default=os.environ.get("HRA_REASONER_MODEL"),
                   help="可选:深度推理模型(仅用于第 1 步提取检索词)")
    p.add_argument("--final-model", default=os.environ.get("HRA_FINAL_MODEL"),
                   help="可选:撰写长编专用模型(默认同 --model)")

    # —— 数据库(可配置) ——
    p.add_argument("--db", default=os.environ.get("HRA_DB_PATH"),
                   help="SQLite 史料库路径(必填,或设 HRA_DB_PATH)")
    p.add_argument("--table", default="historical_cards",
                   help="档案表名(默认 historical_cards)")
    p.add_argument("--search-cols", default="summary,tags",
                   help="用于 LIKE 模糊匹配的列(逗号分隔,默认 summary,tags)")
    p.add_argument("--result-cols", default="fond_id,historical_year,filename,summary",
                   help="检索结果要展示的列(逗号分隔)")
    p.add_argument("--label-cols", default="fond_id,historical_year,filename",
                   help="用于构造出处标签【来源:...】的列(逗号分隔)")

    # —— 输入 ——
    p.add_argument("--materials", help="初始史料文本(与 --materials-file 二选一)")
    p.add_argument("--materials-file", help="初始史料文本文件路径(UTF-8)")
    p.add_argument("--keywords-list",
                   help="手动指定检索词(逗号分隔),跳过第 1 步 AI 侦察(便于离线测试)")

    # —— 行为参数 ——
    p.add_argument("--keywords", type=int, default=3, help="AI 提取的检索词数量(默认 3)")
    p.add_argument("--per-keyword", type=int, default=3, help="每个检索词最多捞取条数(默认 3)")
    p.add_argument("--domain", default="中国近现代史", help="研究领域描述(用于提示词)")
    p.add_argument("--output-type", default="史料长编", help="最终产物的名称(用于提示词)")
    p.add_argument("--temperature", type=float, default=0.1, help="第 1 步温度(默认 0.1)")
    p.add_argument("--final-temperature", type=float, default=0.2, help="第 3 步温度(默认 0.2)")
    p.add_argument("--output", help="将最终长编写入该文件(否则打印到 stdout)")
    p.add_argument("--dry-run", action="store_true",
                   help="仅执行检索并打印补充材料,不调用模型撰写长编")

    # —— 辅助 ——
    p.add_argument("--inspect", action="store_true",
                   help="打印数据库所有表及其列结构后退出(用于确定 --table/--*cols)")
    return p


def split_cols(s):
    return [c.strip() for c in s.split(",") if c.strip()]


# --------------------------------------------------------------------------- #
# 数据库辅助
# --------------------------------------------------------------------------- #
def list_tables(db):
    conn = sqlite3.connect(db)
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()
    conn.close()
    return [r[0] for r in rows]


def describe_table(db, table):
    conn = sqlite3.connect(db)
    rows = conn.execute(f"PRAGMA table_info('{table}')").fetchall()
    conn.close()
    return [{"name": r[1], "type": r[2]} for r in rows]


def retrieve_materials(db, table, search_cols, result_cols, label_cols,
                       keywords, per_keyword):
    conn = sqlite3.connect(db)
    cur = conn.cursor()
    select = ", ".join(result_cols)
    where = " OR ".join(f"{c} LIKE ?" for c in search_cols)
    query = f"SELECT {select} FROM {table} WHERE {where} LIMIT ?"

    collected = []
    seen = set()
    for kw in keywords:
        params = [f"%{kw}%" for _ in search_cols] + [per_keyword]
        cur.execute(query, params)
        for row in cur.fetchall():
            key = tuple(row)
            if key in seen:
                continue
            seen.add(key)
            collected.append(dict(zip(result_cols, row)))
    conn.close()
    return collected


def format_materials(rows, result_cols, label_cols, header="【AI自主追溯到的补充材料】"):
    if not rows:
        return "（未检索到任何补充材料）"
    parts = []
    for i, row in enumerate(rows, 1):
        label = " | ".join(str(row.get(c, "")) for c in label_cols if c in row)
        body = "\n".join(
            f"{c}: {row[c]}" for c in result_cols if c not in label_cols
        )
        parts.append(f"{header} 来源:{label}\n{body}")
    return "\n\n".join(parts)


# --------------------------------------------------------------------------- #
# JSON 稳健解析
# --------------------------------------------------------------------------- #
def extract_json(text):
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start:end + 1]
    return json.loads(text)


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def main():
    args = build_parser().parse_args()

    # —— 检视模式 ——
    if args.inspect:
        if not args.db:
            sys.exit("错误: --inspect 需要 --db 指定数据库路径")
        for t in list_tables(args.db):
            print(f"\n## 表: {t}")
            for col in describe_table(args.db, t):
                print(f"  - {col['name']}  ({col['type']})")
        return

    if not args.db:
        sys.exit("错误: 必须指定 --db(或环境变量 HRA_DB_PATH)")

    search_cols = split_cols(args.search_cols)
    result_cols = split_cols(args.result_cols)
    label_cols = split_cols(args.label_cols)

    # —— 读取初始史料 ——
    # 仅 dry-run + 手动检索词 时可不提供(纯检索校验)
    if args.materials_file:
        with open(args.materials_file, encoding="utf-8") as f:
            initial = f.read()
    elif args.materials:
        initial = args.materials
    elif not (args.dry_run and args.keywords_list):
        sys.exit("错误: 必须提供 --materials 或 --materials-file")
    else:
        initial = ""

    # —— 第 1 步: 确定检索词 ——
    if args.keywords_list:
        keywords = split_cols(args.keywords_list)
        print(f"🕵️ 使用手动指定检索词: {keywords}")
    else:
        from openai import OpenAI
        api_key = args.api_key or os.environ.get("HRA_API_KEY") or os.environ.get("DEEPSEEK_API_KEY")
        if not api_key:
            sys.exit("错误: 未设置 API Key，请通过 --api-key 或环境变量 HRA_API_KEY / DEEPSEEK_API_KEY 提供")
        client = OpenAI(api_key=api_key, base_url=args.base_url)
        reasoner = args.reasoner_model or args.model

        print("🕵️ Agent 正在分析已有材料的缺口...")
        prompt = f"""
你是一位严谨的{args.domain}研究专家。阅读以下几份历史档案摘要。
为了让这段历史事件的叙事更丰满，我们需要去档案总库中追溯哪些被忽略的背景线索？
请提供 {args.keywords} 个极具针对性的搜索短语（比如特定的人名、作物名、或政策词汇）。
强制要求：仅回复一段 JSON 格式的数据，不要有任何其他多余的解释文字。格式如下：
{{"keywords": ["关键词1", "关键词2", "关键词3"]}}

已有材料：
{initial}
"""
        resp = client.chat.completions.create(
            model=reasoner,
            messages=[{"role": "user", "content": prompt}],
            temperature=args.temperature,
            extra_body={"thinking": {"type": "disabled"}},
        )
        reply = resp.choices[0].message.content
        try:
            keywords = extract_json(reply)["keywords"]
        except Exception as e:
            sys.exit(f"错误: 无法解析模型返回的检索词 JSON。\n原始回复:\n{reply}\n原因: {e}")
        print(f"💡 AI 提取出新的检索线索: {keywords}")

    # —— 第 2 步: 本地检索 ——
    print("🔍 正在根据检索线索突击检索本地档案库...")
    rows = retrieve_materials(
        args.db, args.table, search_cols, result_cols, label_cols,
        keywords, args.per_keyword
    )
    new_materials = format_materials(rows, result_cols, label_cols)
    print(f"📚 共检索到 {len(rows)} 条补充材料")

    if args.dry_run:
        print("\n========== 补充材料(草稿) ==========\n")
        print(new_materials)
        return

    # —— 第 3 步: 缝合撰写 ——
    from openai import OpenAI
    api_key = args.api_key or os.environ.get("HRA_API_KEY") or os.environ.get("DEEPSEEK_API_KEY")
    client = OpenAI(api_key=api_key, base_url=args.base_url)
    final_model = args.final_model or args.model

    print("✍️ 正在融合新旧史料，开始撰写学术长编...")
    final_prompt = f"""
你是一位严谨的{args.domain}学者。请基于我提供的【已有材料】以及【AI自主追溯到的补充材料】，编纂一份逻辑深度极高的【{args.output_type}】。
要求：按时间线串联，注意发掘不同机构在同一事件上的互动或叙事温差。必须以 {{材料X: 文件名}} 的格式标注出处。

【已有材料】：
{initial}

{new_materials}
"""
    final_resp = client.chat.completions.create(
        model=final_model,
        messages=[{"role": "user", "content": final_prompt}],
        temperature=args.final_temperature,
        extra_body={"thinking": {"type": "disabled"}},
    )
    result = final_resp.choices[0].message.content

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(result)
        print(f"\n✅ 长编已写入: {args.output}")
    else:
        print("\n========== 史料长编 ==========\n")
        print(result)


if __name__ == "__main__":
    main()
