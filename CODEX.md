# Codex 使用说明

## 目标
维护一个通信/6G 标准情报收集链，重点来源包括 Ericsson Blog、Light Reading 6G、6G Futures。

## 常见任务

### 1. 新增信源
请编辑 `config/sources.yml`，优先使用 RSS；没有 RSS 时使用 `html_list`。新增后运行：

```bash
python src/collector.py collect
python src/collector.py enrich --limit 10
python src/collector.py summarize --limit 10
python src/collector.py weekly --days 7
```

### 2. 修复某个来源抓取失败
检查：
- 是否被反爬；
- 列表页 URL 是否变化；
- `include_url_patterns` 是否过窄；
- 是否需要增加 `keywords`。

不要把解析逻辑写死到正文里，优先保持配置化。

### 3. 优化中文摘要质量
编辑 `prompts/item_summary_zh.md` 和 `prompts/weekly_report_zh.md`，不要直接改业务代码。

没有 `OPENAI_API_KEY` 时，`summarize` 会生成本地抽取式摘要，并注明“本地抽取式摘要，未经过 LLM 精炼”。有 `OPENAI_API_KEY` 时才调用模型。

### 3.1 修复正文抽取质量
优先编辑 `src/extractors.py` 中的域名专用解析器或通用 fallback，不要写死单篇文章 URL。

抽取链路会记录：
- `data/raw_html/{item_id}.html`
- `data/extracted_text/{item_id}.txt`
- 数据库字段 `extractor`、`content_len`、`extract_confidence`、`failure_reason`

如果检测到 paywall、login required 或 Cloudflare/JavaScript challenge，不要绕过；只标记 `failure_reason`。Light Reading 可通过环境变量 `LIGHTREADING_COOKIE` 使用合法 Cookie，但不要输出 Cookie。

### 4. 增加 3GPP/厂商一手来源
建议增加：
- 3GPP news / specs / dynareport
- O-RAN Alliance news
- Qualcomm OnQ blog / RCR Wireless Qualcomm column
- Nokia Bell Labs / Huawei / ZTE official news

### 5. 输出格式
默认输出：
- `outputs/weekly_report_YYYYMMDD.md`
- `outputs/items_YYYYMMDD.csv`
- `outputs/weekly_items_YYYYMMDD.json`

## 质量规则
摘要必须区分：
- A：标准组织/正式规范/会议报告
- B：厂商官方博客/白皮书
- C：行业媒体报道
- D：独立分析博客/Newsletter/Substack
- E：未验证观点或作者推断
