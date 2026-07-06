# Codex 使用说明

## 目标

维护一个通信/6G 标准情报链，重点来源包括 Ericsson Blog、Light Reading 6G、6G Futures。工具链不仅收集标题和链接，还要下载正文、抽取正文、生成中文摘要、分类整理，并输出可阅读的中文 PDF 报告。

## 常见任务

### 1. 完整生成最近 30 天分类报告

```bash
python src/collector.py run-all --days 30 --limit 100
python src/classify_items.py --days 30
python src/render_pdf_report.py --latest
```

一键运行：

```bash
python src/generate_classified_report.py --days 30 --limit 100
```

输出：

- `outputs/classified_items_YYYYMMDD.json`
- `outputs/classified_items_YYYYMMDD.csv`
- `outputs/blog_classified_report_YYYYMMDD.md`
- `outputs/blog_classified_report_YYYYMMDD.html`
- `outputs/blog_classified_report_YYYYMMDD.pdf`

如果没有 `OPENAI_API_KEY`，不要失败退出；使用本地抽取式摘要和关键词规则分类，并在报告中注明“本地规则生成，未经过 LLM 精炼”。

### 2. 新增信源

编辑 `config/sources.yml`，优先使用 RSS；没有 RSS 时使用 `html_list`。新增后运行：

```bash
python src/collector.py collect
python src/collector.py enrich --limit 10
python src/collector.py summarize --limit 10
python src/collector.py weekly --days 7
```

### 3. 修复某个来源抓取失败

检查：

- 是否被反爬；
- 列表页 URL 是否变化；
- `include_url_patterns` 是否过窄；
- 是否需要调整 `keywords`；
- 是否需要增强 `src/extractors.py` 的域名专用解析器或通用 fallback。

不要写死单篇文章 URL。优先保持 `config/sources.yml` 和解析逻辑可复用。

### 4. 优化正文抽取质量

优先编辑 `src/extractors.py` 中的域名专用解析器或通用 fallback。抽取链路会记录：

- `data/raw_html/{item_id}.html`
- `data/extracted_text/{item_id}.txt`
- 数据库字段 `extractor`、`content_len`、`extract_confidence`、`failure_reason`

如果检测到 paywall、login required 或 Cloudflare/JavaScript challenge，不要绕过；只标记 `failure_reason`。Light Reading 可通过环境变量 `LIGHTREADING_COOKIE` 使用合法 Cookie，但不要输出 Cookie。

### 5. 优化分类规则

分类脚本是 `src/classify_items.py`。本地规则主要维护这些词表：

- 一级分类关键词：监管与频谱、标准与产业组织、公司战略与资本市场、产业与市场。
- 技术关键词：O-RAN、Open RAN、AI-RAN、ISAC、waveform、IMS、security、NTN、chipset、spectrum sharing 等。
- 研究相关关键词：6G、3GPP、RAN、O-RAN、ISAC、标准专利、频谱/覆盖、AI-RAN。

如果 `OPENAI_API_KEY` 存在，脚本会优先使用 LLM 做结构化分类；失败时自动回退本地规则。

### 6. 生成 PDF

PDF 脚本是 `src/render_pdf_report.py`。优先路径是 Markdown -> HTML -> Playwright `page.pdf()`。首次使用 Playwright 需要：

```bash
python -m playwright install chromium
```

如果浏览器不可用，脚本会降级为 reportlab 生成 PDF，仍保留原文链接。

## 质量规则

摘要和报告必须区分：

- A：标准组织正式规范/会议报告；
- B：厂商官方博客/白皮书；
- C：行业媒体报道；
- D：独立分析博客/Newsletter/Substack；
- E：未验证观点或作者推断。

Light Reading 和 6G Futures 不是正式标准来源。报告中涉及 3GPP、O-RAN、频谱、标准专利、ISAC、AI-RAN 等判断时，必须建议回溯一手资料。
