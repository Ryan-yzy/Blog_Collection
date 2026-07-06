# Telecom Intel Chain

一个面向 6G / 3GPP / RAN / O-RAN / 通信厂商动态的轻量级情报收集、正文解析、分类整理和报告生成工具链，适合在 GitHub + Codex 中维护。

## 重点信源

- Ericsson Blog：厂商官方技术/标准博客，适合跟踪 6G、3GPP、O-RAN、MRSS、RAN 架构等。
- Light Reading 6G：行业媒体，适合发现产业动态、运营商/设备商/芯片商观点。它不是正式标准来源，关键事实需要回溯原始公告或标准资料。
- 6G Futures：Guy Daniels 的 Substack，适合跟踪 3GPP 会议观察和产业博弈分析。它属于独立分析/作者推断，不应直接当作标准事实。

## 快速开始

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

如果使用 Playwright 生成 PDF，首次运行还需要安装 Chromium：

```bash
python -m playwright install chromium
```

## 完整运行

```bash
python src/collector.py run-all --days 30 --limit 100
python src/classify_items.py --days 30
python src/render_pdf_report.py --latest
```

也可以一键运行：

```bash
python src/generate_classified_report.py --days 30 --limit 100
```

没有 `OPENAI_API_KEY` 时，工具不会失败退出，会使用本地抽取式摘要和关键词规则分类，并在报告里注明“本地规则生成，未经过 LLM 精炼”。配置 `OPENAI_API_KEY` 后，摘要和分类阶段会优先使用 LLM。

## 分类体系

每篇文章会输出：

- `primary_category`：产业与市场、标准与产业组织、技术观点、监管与频谱、公司战略与资本市场、其他。
- `technical_category`：当一级分类是技术观点时，细分为 6G 空口与波形、6G RAN 架构、O-RAN / Open RAN、AI-native / AI-RAN、ISAC、频谱共享与覆盖增强、核心网 / IMS / 业务平台、安全与韧性、终端/芯片/射频、NTN / 卫星通信等。
- `industry_category`：当一级分类是产业与市场时，细分为运营商部署、设备商战略、芯片与算力产业、应用前景、市场预测、地缘政治与供应链等。
- `summary_zh`、`key_points`、`why_it_matters`、`relevance_to_my_research`、`source_type_judgement`、`follow_up_actions` 等结构化字段。

本地规则会重点识别 `spectrum`、`FCC`、`O-RAN`、`fronthaul`、`ISAC`、`sensing`、`waveform`、`AI-RAN`、`IMS`、`security`、`NTN`、`3GPP`、`Release 21` 等关键词。

## 输出

- `outputs/weekly_report_YYYYMMDD.md`：收集链生成的中文周报草稿。
- `outputs/items_YYYYMMDD.csv`：文章索引。
- `outputs/weekly_items_YYYYMMDD.json`：周报结构化数据。
- `outputs/classified_items_YYYYMMDD.json`：分类后的结构化 JSON。
- `outputs/classified_items_YYYYMMDD.csv`：分类后的 CSV。
- `outputs/blog_classified_report_YYYYMMDD.md`：分类简报 Markdown。
- `outputs/blog_classified_report_YYYYMMDD.html`：分类简报 HTML。
- `outputs/blog_classified_report_YYYYMMDD.pdf`：中文 PDF 报告，保留可点击原文链接。
- `data/intel.db`：SQLite 数据库。
- `data/raw_html/{item_id}.html`：enrich 阶段保存的原始 HTML。
- `data/extracted_text/{item_id}.txt`：抽取后的正文。

数据库会记录 `extractor`、`content_len`、`extract_confidence`、`failure_reason` 等字段，便于判断失败发生在抓取、正文抽取还是摘要阶段。

## 正文抽取

`src/extractors.py` 提供 Ericsson Blog、Light Reading、Substack 的域名专用解析器，并按以下顺序降级：

1. 域名专用解析器；
2. `trafilatura`；
3. `readability-lxml`；
4. BeautifulSoup `article/main` fallback。

解析器会清理 cookie、subscribe、advertisement、related articles 等噪声。检测到 paywall、login required 或 JavaScript/Cloudflare challenge 时，不会尝试绕过，只会在 `failure_reason` 中标注原因。

Light Reading 如需合法会话 Cookie，可通过环境变量 `LIGHTREADING_COOKIE` 提供；工具只用于请求，不会输出 Cookie。

## GitHub Actions

如果启用 `.github/workflows/weekly.yml`，建议在 GitHub Secrets 中配置：

- `OPENAI_API_KEY`

## 推荐工作方式

1. 让 GitHub Actions 定时抓取和生成草稿。
2. 用 Codex 每周检查失败来源、修复解析器、补充信源。
3. 对 Light Reading 和 6G Futures 的媒体/分析内容，人工回溯 3GPP、O-RAN、厂商博客、FCC/NTIA/ITU/GSMA 等一手来源。
