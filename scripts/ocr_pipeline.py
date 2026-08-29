#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ocr_pipeline.py — 史料 PDF 预分类 + OCR 流水线

流程（在 OCR 之前先「分诊」）:
  1. 预分类   : 调用 node classify_pdf.js（pdf-inspector，毫秒级）
                判定 TextBased / Scanned / ImageBased / Mixed，并给出需 OCR 的页码
  2. 文字层   : 文字页直接本地提取 Markdown（pdf-inspector，约 150ms/文档）
  3. 内容分类 : （可选，需 HRA_API_KEY）用大模型读开头文字，
                判定「文章/书籍/期刊/报纸/档案」等文献类型 + 主题标签 + 年份
  4. OCR      : （可选，需 HRA_VISION_MODEL）仅渲染需 OCR 的页并交给视觉大模型识别
  5. 入库     : 合并文字层与 OCR 结果，写入 SQLite（兼容 history-research-agent 检索）

环境变量（全部可选，未配置则对应步骤自动跳过）:
  HRA_API_KEY          DeepSeek 等 OpenAI 兼容 Key（内容分类）
  HRA_BASE_URL         默认 https://api.deepseek.com
  HRA_MODEL            默认 deepseek-chat（内容分类用）
  HRA_VISION_BASE_URL  视觉模型接口（OCR 用），如 https://dashscope.aliyuncs.com/compatible-mode/v1
  HRA_VISION_MODEL     视觉模型名，如 qwen-vl-max / glm-4v-plus
  HRA_VISION_API_KEY   视觉模型 Key（默认复用 HRA_API_KEY）

用法:
  python ocr_pipeline.py <pdf或目录> [--recursive] [--db 库路径] [--out-dir 输出目录]
                         [--render-dpi 200] [--classify-only]

示例:
  # 只做预分类（不需要任何 Key）
  python ocr_pipeline.py "F:/已整理/病虫害 书" --recursive --classify-only

  # 全流程：分类 + 内容分类 + OCR + 入库
  export HRA_API_KEY=sk-xxx HRA_VISION_MODEL=qwen-vl-max HRA_VISION_API_KEY=sk-xxx
  python ocr_pipeline.py "F:/已整理" --recursive --db "F:/已整理/meitan_historical_cards.db" \
         --out-dir "F:/已整理/ocr输出"

入库表（自动创建）:
  pdf_documents(fond_id, historical_year, filename, summary, tags, pdf_type, content)
  之后可用 history-research-agent 检索:
  python research_workflow.py --db <库> --table pdf_documents \
      --search-cols summary,tags,content --result-cols historical_year,filename,summary,content \
      --label-cols fond_id,historical_year,filename --materials-file 初始材料.txt --output 长编.md
"""

import argparse
import base64
import json
import os
import re
import sqlite3
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CLASSIFY_JS = os.path.join(HERE, "classify_pdf.js")

DEFAULT_DB = os.path.join(HERE, "pdf_documents.db")


# --------------------------------------------------------------------------- #
# 第 1+2 步：pdf-inspector 预分类 + 文字层提取（Node 子进程）
# --------------------------------------------------------------------------- #
def run_classifier(paths, recursive, out_dir):
    cmd = ["node", CLASSIFY_JS] + paths
    if recursive:
        cmd.insert(2, "--recursive")
    report_path = os.path.join(HERE, ".classification_report.json")
    cmd += ["--json", report_path, "--out", out_dir]
    print("🩺 正在预分类（pdf-inspector 分诊）...")
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", shell=False)
    if r.returncode != 0:
        sys.exit(f"预分类失败:\n{r.stdout}\n{r.stderr}")
    with open(report_path, encoding="utf-8") as f:
        return json.load(f)


# --------------------------------------------------------------------------- #
# 第 3 步：LLM 内容分类（文献类型 + 主题标签 + 年份）
# --------------------------------------------------------------------------- #
DOC_TYPES = "书籍,文章,期刊,报纸,档案文书,地方志,口述史,其他"


def llm_classify(text, api_key, base_url, model):
    from openai import OpenAI
    client = OpenAI(api_key=api_key, base_url=base_url)
    prompt = f"""你是历史文献整理专家。阅读以下文献开头部分，输出其分类信息。
强制要求：仅回复一段 JSON，不要其他文字。格式：
{{"doc_type": "从[{DOC_TYPES}]中选一个", "topic_tags": ["最多5个主题标签"], "year": "文献所属或成文年份，未知则留空", "summary": "一句话摘要（30字内）"}}

文献开头：
{text[:2000]}"""
    resp = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.1,
    )
    reply = resp.choices[0].message.content.strip()
    if reply.startswith("```"):
        reply = reply.split("\n", 1)[-1]
    if reply.endswith("```"):
        reply = reply[:-3]
    s, e = reply.find("{"), reply.rfind("}")
    return json.loads(reply[s:e + 1])


# --------------------------------------------------------------------------- #
# 第 4 步：仅对需 OCR 的页渲染并调用视觉模型
# --------------------------------------------------------------------------- #
def render_pages(pdf_path, page_numbers_1idx, dpi, work_dir):
    import pymupdf
    os.makedirs(work_dir, exist_ok=True)
    doc = pymupdf.open(pdf_path)
    images = []
    for p1 in page_numbers_1idx:
        p0 = p1 - 1
        if p0 >= len(doc):
            continue
        pix = doc[p0].get_pixmap(dpi=dpi)
        img = os.path.join(work_dir, f"page_{p1:04d}.png")
        pix.save(img)
        images.append((p1, img))
    doc.close()
    return images


def vision_ocr(image_path, api_key, base_url, model):
    from openai import OpenAI
    client = OpenAI(api_key=api_key, base_url=base_url)
    with open(image_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    resp = client.chat.completions.create(
        model=model,
        messages=[{
            "role": "user",
            "content": [
                {"type": "image_url",
                 "image_url": {"url": f"data:image/png;base64,{b64}"}},
                {"type": "text", "text":
                    "请精确转录这页史料图像中的全部文字（简体中文史料，可能含竖排、"
                    "手写、繁体）。保留原有段落顺序；无法辨认的字用「□」占位。"
                    "只输出转录文本，不要解释。"},
            ],
        }],
        temperature=0.0,
    )
    return resp.choices[0].message.content.strip()


# --------------------------------------------------------------------------- #
# 第 5 步：入库（兼容 history-research-agent）
# --------------------------------------------------------------------------- #
DDL = """
CREATE TABLE IF NOT EXISTS pdf_documents (
    fond_id         TEXT,
    historical_year TEXT,
    filename        TEXT,
    summary         TEXT,
    tags            TEXT,
    pdf_type        TEXT,
    content         TEXT,
    UNIQUE(filename)
)
"""


def guess_year(name, llm_year=""):
    m = re.search(r"(19\d{2}|20\d{2})", name)
    return m.group(1) if m else (llm_year or "")


def upsert(conn, record):
    conn.execute(
        """INSERT INTO pdf_documents
           (fond_id, historical_year, filename, summary, tags, pdf_type, content)
           VALUES (?,?,?,?,?,?,?)
           ON CONFLICT(filename) DO UPDATE SET
             historical_year=excluded.historical_year,
             summary=excluded.summary, tags=excluded.tags,
             pdf_type=excluded.pdf_type, content=excluded.content""",
        (record["fond_id"], record["historical_year"], record["filename"],
         record["summary"], record["tags"], record["pdf_type"], record["content"]),
    )
    conn.commit()


# --------------------------------------------------------------------------- #
def main():
    p = argparse.ArgumentParser(description="史料 PDF 预分类 + OCR 流水线")
    p.add_argument("paths", nargs="+", help="PDF 文件或目录")
    p.add_argument("--recursive", "-r", action="store_true", help="递归扫描目录")
    p.add_argument("--db", default=DEFAULT_DB, help=f"SQLite 库路径（默认 {DEFAULT_DB}）")
    p.add_argument("--out-dir", default=os.path.join(HERE, "classified"),
                   help="Markdown 输出目录（默认 ./classified）")
    p.add_argument("--render-dpi", type=int, default=200, help="OCR 页渲染 DPI（默认 200）")
    p.add_argument("--classify-only", action="store_true",
                   help="只做预分类不入库、不 OCR")
    args = p.parse_args()

    api_key = os.environ.get("HRA_API_KEY") or os.environ.get("DEEPSEEK_API_KEY")
    base_url = os.environ.get("HRA_BASE_URL", "https://api.deepseek.com")
    model = os.environ.get("HRA_MODEL", "deepseek-chat")
    v_model = os.environ.get("HRA_VISION_MODEL")
    v_base = os.environ.get("HRA_VISION_BASE_URL", "https://api.deepseek.com")
    v_key = os.environ.get("HRA_VISION_API_KEY") or api_key

    report = run_classifier(args.paths, args.recursive, args.out_dir)
    ok_files = [f for f in report["files"] if "error" not in f]
    if not ok_files:
        sys.exit("没有任何 PDF 分类成功。")

    print(f"\n✅ 预分类完成: {len(ok_files)} 个文档 "
          f"({json.dumps(report.get('summary', {}), ensure_ascii=False)})")

    if args.classify_only:
        for f in report["files"]:
            if "error" in f:
                print(f"  ❌ {f['base']}: {f['error']}")
            else:
                print(f"  {f['base']}  →  {f['pdfType']}, 需OCR {f['ocrPageCount']}/{f['pageCount']} 页")
        return

    conn = sqlite3.connect(args.db)
    conn.execute(DDL)

    for f in ok_files:
        base = f["base"]
        print(f"\n──── 处理: {base}")

        # 内容分类（可选）
        doc_type, tags, llm_year, summary = "", "", "", ""
        md_path = f.get("markdownPath")
        if api_key and md_path and os.path.exists(md_path):
            with open(md_path, encoding="utf-8") as fh:
                md_text = fh.read()
            usable = md_text.replace("<!--", "").replace("-->", "")
            # 找前几页非空文字给 LLM
            if len(usable.strip()) > 80:
                try:
                    info = llm_classify(usable, api_key, base_url, model)
                    doc_type = info.get("doc_type", "")
                    tags = ",".join(info.get("topic_tags", []))
                    llm_year = info.get("year", "")
                    summary = info.get("summary", "")
                    print(f"  🏷️  内容分类: {doc_type} | {tags} | {llm_year}")
                except Exception as e:
                    print(f"  ⚠️  内容分类失败（跳过）: {e}")

        # OCR（可选）：仅对需 OCR 的页
        content = ""
        if md_path and os.path.exists(md_path):
            with open(md_path, encoding="utf-8") as fh:
                content = fh.read()
        if f["ocrPageCount"] > 0 and v_model and v_key:
            print(f"  🔍 OCR {f['ocrPageCount']} 页（{v_model}）...")
            work_dir = os.path.join(args.out_dir, ".render", re.sub(r"[^\w]+", "_", base))
            imgs = render_pages(f["file"], f["pagesNeedingOcr"], args.render_dpi, work_dir)
            ocr_parts = []
            for p1, img in imgs:
                try:
                    text = vision_ocr(img, v_key, v_base, v_model)
                    ocr_parts.append(f"<!-- 第 {p1} 页（OCR） -->\n{text}")
                    print(f"     第 {p1} 页 ✓")
                except Exception as e:
                    print(f"     第 {p1} 页 ✗ {e}")
            content = (content + "\n\n" + "\n\n".join(ocr_parts)).strip()
            merged = os.path.join(args.out_dir, re.sub(r"\.pdf$", "", base, flags=re.I) + ".md")
            with open(merged, "w", encoding="utf-8") as fh:
                fh.write(content)
        elif f["ocrPageCount"] > 0:
            print(f"  ⚠️  {f['ocrPageCount']} 页需 OCR，但未配置视觉模型"
                  f"（HRA_VISION_MODEL），仅保留文字层与页码清单")

        if not summary:
            summary = content.strip().replace("\n", " ")[:120]
        record = {
            "fond_id": doc_type or f["pdfType"],
            "historical_year": guess_year(base, llm_year),
            "filename": base,
            "summary": summary,
            "tags": ",".join(t for t in [f["pdfType"], doc_type, tags] if t),
            "pdf_type": f["pdfType"],
            "content": content,
        }
        upsert(conn, record)
        print(f"  💾 已入库: {args.db} (pdf_documents)")

    conn.close()
    print(f"\n🏁 完成。后续可用 history-research-agent 检索该库（--table pdf_documents）。")


if __name__ == "__main__":
    main()
