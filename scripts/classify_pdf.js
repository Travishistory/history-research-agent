#!/usr/bin/env node
/**
 * classify_pdf.js — PDF 预分类「分诊台」
 *
 * 用途：在 OCR 之前先判断 PDF 类型（文字版 / 扫描版 / 图片版 / 混合型），
 *       文字页直接本地提取 Markdown，只有真正需要 OCR 的页面才列出页码。
 *
 * 用法：
 *   node classify_pdf.js <文件或目录> [更多路径...]
 *
 * 选项：
 *   --recursive, -r        递归扫描目录下的 .pdf
 *   --json <路径>          把分类报告写入 JSON 文件（供后续 OCR 流水线消费）
 *   --extract              文字版/混合型的可读页直接提取 Markdown，
 *                          写到 <输出目录>/<原文件名>.md（默认输出目录 ./classified）
 *   --out <目录>           指定输出目录（默认 ./classified）
 *   --quiet                只输出汇总表，不逐文件打印
 *
 * 示例：
 *   node classify_pdf.js "F:/已整理/病虫害 书/冯绍隆_茶树密植免耕高产栽培技术_1980.pdf"
 *   node classify_pdf.js -r --extract --out "F:/已整理/classified" "F:/已整理"
 */

const fs = require('fs');
const path = require('path');
const { classifyPdfAsync, extractPagesMarkdownAsync } = require('@firecrawl/pdf-inspector');

const TYPE_CN = {
  TextBased: '文字版（无需 OCR）',
  Scanned: '扫描版（需 OCR）',
  ImageBased: '图片版（需 OCR）',
  Mixed: '混合型（部分页需 OCR）',
};

function parseArgs(argv) {
  const opts = { paths: [], recursive: false, extract: false, json: null, out: 'classified', quiet: false };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--recursive' || a === '-r') opts.recursive = true;
    else if (a === '--extract') opts.extract = true;
    else if (a === '--quiet' || a === '-q') opts.quiet = true;
    else if (a === '--json') opts.json = argv[++i];
    else if (a === '--out' || a === '-o') opts.out = argv[++i];
    else if (a === '--help' || a === '-h') {
      console.log(fs.readFileSync(__filename, 'utf-8').split('*/')[0] + '*/');
      process.exit(0);
    } else opts.paths.push(a);
  }
  return opts;
}

function collectPdfs(paths, recursive) {
  const files = [];
  for (const p of paths) {
    if (!fs.existsSync(p)) { console.error(`警告: 路径不存在，跳过 ${p}`); continue; }
    const st = fs.statSync(p);
    if (st.isFile()) { if (/\.pdf$/i.test(p)) files.push(p); }
    else {
      const walk = (dir) => {
        for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
          const fp = path.join(dir, e.name);
          if (e.isDirectory()) { if (recursive) walk(fp); }
          else if (/\.pdf$/i.test(e.name)) files.push(fp);
        }
      };
      walk(p);
    }
  }
  return files;
}

function fmtPageRanges(pages, maxShow = 40) {
  if (pages.length === 0) return '无';
  const ranges = [];
  let start = pages[0], prev = pages[0];
  for (let i = 1; i <= pages.length; i++) {
    const p = pages[i];
    if (p !== prev + 1) { ranges.push(start === prev ? `${start}` : `${start}-${prev}`); start = p; }
    prev = p;
  }
  const s = ranges.join(',');
  return ranges.length > maxShow ? s.slice(0, s.lastIndexOf(',', s.length / 2)) + '…' : s;
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.paths.length === 0) {
    console.error('错误: 请至少提供一个 PDF 文件或目录。用法见 --help');
    process.exit(1);
  }
  const files = collectPdfs(opts.paths, opts.recursive);
  if (files.length === 0) { console.error('错误: 未找到任何 PDF 文件。'); process.exit(1); }

  const report = { generatedAt: new Date().toISOString(), totalFiles: files.length, files: [] };
  const summary = { TextBased: 0, Scanned: 0, ImageBased: 0, Mixed: 0, error: 0 };

  if (opts.extract) fs.mkdirSync(opts.out, { recursive: true });

  for (const file of files) {
    const entry = { file, base: path.basename(file) };
    try {
      const buf = fs.readFileSync(file);
      const t0 = Date.now();
      const cls = await classifyPdfAsync(buf);
      const ms = Date.now() - t0;
      entry.pdfType = cls.pdfType;
      entry.pageCount = cls.pageCount;
      entry.confidence = +cls.confidence.toFixed(3);
      // 0-indexed → 1-indexed（方便人工核对）
      entry.pagesNeedingOcr = cls.pagesNeedingOcr.map(p => p + 1);
      entry.ocrPageCount = cls.pagesNeedingOcr.length;
      entry.classifyMs = ms;
      summary[cls.pdfType]++;

      let mdPath = null;
      if (opts.extract && cls.pdfType !== 'Scanned' && cls.pdfType !== 'ImageBased') {
        const ex = await extractPagesMarkdownAsync(buf);
        const md = ex.pages.map(pg => `<!-- 第 ${pg.page + 1} 页${pg.needsOcr ? `（需 OCR: ${pg.ocrReason || '未知原因'}）` : ''} -->\n${pg.markdown}`).join('\n\n');
        const safe = entry.base.replace(/\.pdf$/i, '') + '.md';
        mdPath = path.join(opts.out, safe);
        fs.writeFileSync(mdPath, md, 'utf-8');
        entry.markdownPath = mdPath;
        entry.pagesWithTables = ex.pagesWithTables;
        entry.pagesWithColumns = ex.pagesWithColumns;
      }
      report.files.push(entry);

      if (!opts.quiet) {
        console.log(`📄 ${entry.base}`);
        console.log(`   类型: ${cls.pdfType}（${TYPE_CN[cls.pdfType]}）  置信度: ${entry.confidence}  ${ms}ms`);
        console.log(`   页数: ${cls.pageCount}  需 OCR 页: ${entry.ocrPageCount}（${fmtPageRanges(entry.pagesNeedingOcr)}）`);
        if (mdPath) console.log(`   已提取文字层 → ${mdPath}`);
        console.log('');
      }
    } catch (e) {
      summary.error++;
      entry.error = String(e.message || e);
      report.files.push(entry);
      if (!opts.quiet) console.log(`❌ ${entry.base}  解析失败: ${entry.error}\n`);
    }
  }

  report.summary = summary;
  if (opts.json) {
    fs.mkdirSync(path.dirname(path.resolve(opts.json)), { recursive: true });
    fs.writeFileSync(opts.json, JSON.stringify(report, null, 2), 'utf-8');
    console.log(`📝 分类报告已写入: ${opts.json}`);
  }

  console.log('========== 汇总 ==========');
  console.log(`总计 ${files.length} 个 PDF（${Date.now()}）`);
  for (const [k, v] of Object.entries(summary)) if (v) console.log(`  ${k}（${TYPE_CN[k] || '解析失败'}）: ${v}`);
}

main().catch(e => { console.error(e); process.exit(1); });
