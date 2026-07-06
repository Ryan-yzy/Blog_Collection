# Telecom Intel Chain

一个面向 6G / 3GPP / RAN / O-RAN / 通信厂商动态的轻量级情报收集与周报生成工具链，适合在 GitHub + Codex 中维护。

## 重点信源

- Ericsson Blog：厂商官方技术/标准博客，适合跟踪 6G、3GPP、O-RAN、MRSS、RAN 架构等。
- Light Reading 6G：行业媒体，适合发现产业动态、运营商/设备商/芯片商观点。
- 6G Futures：Guy Daniels 的 Substack，适合跟踪 3GPP 会议观察和产业博弈分析。

## 快速开始

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python src/collector.py collect
python src/collector.py enrich --limit 20
python src/collector.py summarize --limit 20   # 需要 OPENAI_API_KEY
python src/collector.py weekly --days 7
python src/collector.py export
```

一键运行：

```bash
OPENAI_API_KEY=sk-... python src/collector.py run-all --days 7 --limit 30
```

## 配置来源

编辑 `config/sources.yml`。优先使用 RSS；无 RSS 的站点用 `html_list` 从列表页抓取候选文章链接。

```yaml
- id: sixg_futures
  name: 6G Futures
  type: rss
  quality: D
  feed_url: https://6gfutures.substack.com/feed
```

## 输出

- `outputs/weekly_report_YYYYMMDD.md`：中文周报
- `outputs/items_YYYYMMDD.csv`：文章索引
- `outputs/weekly_items_YYYYMMDD.json`：本周结构化数据
- `data/intel.db`：SQLite 数据库

## GitHub Actions

`.github/workflows/weekly.yml` 会在每周一运行。需要在 GitHub Secrets 中配置：

- `OPENAI_API_KEY`

## 推荐工作方式

1. 让 GitHub Actions 定时抓取和生成草稿。
2. 用 Codex 每周检查失败来源、修复解析器、补充信源。
3. 人工审核周报中“媒体报道”和“作者推断”部分，必要时回溯 3GPP / 厂商原文。
