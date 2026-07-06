from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import feedparser
import requests
import yaml
from bs4 import BeautifulSoup
from dateutil import parser as date_parser
from jinja2 import Template
from tenacity import retry, stop_after_attempt, wait_exponential

from extractors import clean_text, extract_article

try:
    from openai import OpenAI
except Exception:  # pragma: no cover
    OpenAI = None

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "intel.db"
OUTPUT_DIR = ROOT / "outputs"
RAW_HTML_DIR = ROOT / "data" / "raw_html"
EXTRACTED_TEXT_DIR = ROOT / "data" / "extracted_text"
USER_AGENT = "telecom-intel-chain/0.1 (+https://github.com/your-org/telecom-intel-chain)"


@dataclass
class Candidate:
    source_id: str
    source_name: str
    source_quality: str
    title: str
    url: str
    published_at: str | None = None
    snippet: str | None = None
    content: str | None = None
    author: str | None = None


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def normalize_date(value: str | None) -> str | None:
    if not value:
        return None
    candidate = value.split("|", 1)[0].strip()
    try:
        return date_parser.parse(candidate).isoformat()
    except Exception:
        return value


def canonical_url(url: str) -> str:
    parsed = urlparse(url)
    path = parsed.path.rstrip("/") or "/"
    return parsed._replace(path=path, query="", fragment="").geturl()


def load_sources(path: Path) -> list[dict[str, Any]]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["sources"]


@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=8))
def fetch_url(url: str) -> str:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8,zh;q=0.7",
    }
    if "lightreading.com" in urlparse(url).netloc.lower() and os.getenv("LIGHTREADING_COOKIE"):
        headers["Cookie"] = os.getenv("LIGHTREADING_COOKIE", "")
    resp = requests.get(url, headers=headers, timeout=25)
    resp.raise_for_status()
    return resp.text


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as con:
        con.execute(
            """
            CREATE TABLE IF NOT EXISTS items (
                id TEXT PRIMARY KEY,
                source_id TEXT,
                source_name TEXT,
                source_quality TEXT,
                title TEXT,
                url TEXT UNIQUE,
                published_at TEXT,
                discovered_at TEXT,
                snippet TEXT,
                content TEXT,
                content_hash TEXT,
                summary_zh TEXT,
                tags_json TEXT,
                author TEXT,
                extractor TEXT,
                content_len INTEGER DEFAULT 0,
                extract_confidence REAL DEFAULT 0,
                failure_reason TEXT,
                status TEXT DEFAULT 'new'
            )
            """
        )
        ensure_columns(con)
        con.execute("CREATE INDEX IF NOT EXISTS idx_items_date ON items(published_at)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_items_source ON items(source_id)")


def ensure_columns(con: sqlite3.Connection) -> None:
    existing = {row[1] for row in con.execute("PRAGMA table_info(items)")}
    migrations = {
        "author": "ALTER TABLE items ADD COLUMN author TEXT",
        "extractor": "ALTER TABLE items ADD COLUMN extractor TEXT",
        "content_len": "ALTER TABLE items ADD COLUMN content_len INTEGER DEFAULT 0",
        "extract_confidence": "ALTER TABLE items ADD COLUMN extract_confidence REAL DEFAULT 0",
        "failure_reason": "ALTER TABLE items ADD COLUMN failure_reason TEXT",
    }
    for column, sql in migrations.items():
        if column not in existing:
            con.execute(sql)
    con.execute("UPDATE items SET content_len=length(content) WHERE content IS NOT NULL AND COALESCE(content_len, 0) = 0")


def keyword_match(text: str, keywords: list[str]) -> bool:
    if not keywords:
        return True
    t = text.lower()
    return any(k.lower() in t for k in keywords)


def entry_html_text(value: str | None) -> str:
    if not value:
        return ""
    return clean_text(BeautifulSoup(value, "html.parser").get_text("\n", strip=True))


def entry_full_content(entry: Any) -> str | None:
    content_items = getattr(entry, "content", None)
    if content_items:
        value = getattr(content_items[0], "value", None)
        text = entry_html_text(value)
        if len(text) > 500:
            return text
    return None


def collect_rss(source: dict[str, Any]) -> list[Candidate]:
    feed = feedparser.parse(source["feed_url"])
    out: list[Candidate] = []
    for e in feed.entries:
        title = getattr(e, "title", "").strip()
        url = canonical_url(getattr(e, "link", "").strip())
        if not title or not url:
            continue
        snippet = entry_html_text(getattr(e, "summary", ""))
        content = entry_full_content(e)
        text_for_filter = f"{title} {snippet} {content or ''}"
        if not keyword_match(text_for_filter, source.get("keywords", [])):
            continue
        published = None
        for key in ("published", "updated"):
            value = getattr(e, key, None)
            if value:
                published = normalize_date(value)
                break
        author = getattr(e, "author", None)
        out.append(Candidate(source["id"], source["name"], source.get("quality", ""), title, url, published, snippet, content, author))
    return out


def collect_html_list(source: dict[str, Any]) -> list[Candidate]:
    html = fetch_url(source["list_url"])
    soup = BeautifulSoup(html, "html.parser")
    seen: set[str] = set()
    out: list[Candidate] = []
    include_patterns = source.get("include_url_patterns", [])
    exclude_patterns = source.get("exclude_url_patterns", [])
    for a in soup.find_all("a", href=True):
        href = a.get("href", "")
        url = canonical_url(urljoin(source.get("base_url", source["list_url"]), href))
        parsed = urlparse(url)
        if source.get("base_url") and urlparse(source["base_url"]).netloc not in parsed.netloc:
            continue
        if url == canonical_url(source["list_url"]):
            continue
        if include_patterns and not any(p in parsed.path for p in include_patterns):
            continue
        if exclude_patterns and any(p in parsed.path for p in exclude_patterns):
            continue
        title = a.get_text(" ", strip=True) or (a.get("title") or "").strip()
        if len(title) < 8 or len(title) > 220:
            continue
        if not keyword_match(f"{title} {url}", source.get("keywords", [])):
            continue
        if url in seen:
            continue
        seen.add(url)
        out.append(Candidate(source["id"], source["name"], source.get("quality", ""), title, url))
    return out


def write_text_artifact(item_id: str, content: str) -> None:
    EXTRACTED_TEXT_DIR.mkdir(parents=True, exist_ok=True)
    (EXTRACTED_TEXT_DIR / f"{item_id}.txt").write_text(content, encoding="utf-8")


def upsert_candidates(candidates: list[Candidate]) -> int:
    inserted = 0
    with sqlite3.connect(DB_PATH) as con:
        for c in candidates:
            item_id = sha256(canonical_url(c.url))[:16]
            content = c.content.strip() if c.content else None
            content_hash = sha256(content) if content else None
            content_len = len(content) if content else 0
            status = "extracted" if content else "new"
            extractor = "rss_content" if content else None
            confidence = 0.95 if content else 0
            try:
                con.execute(
                    """
                    INSERT INTO items
                    (id, source_id, source_name, source_quality, title, url, published_at, discovered_at,
                     snippet, content, content_hash, author, extractor, content_len, extract_confidence, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item_id,
                        c.source_id,
                        c.source_name,
                        c.source_quality,
                        c.title,
                        canonical_url(c.url),
                        c.published_at,
                        now_iso(),
                        c.snippet,
                        content,
                        content_hash,
                        c.author,
                        extractor,
                        content_len,
                        confidence,
                        status,
                    ),
                )
                if content:
                    write_text_artifact(item_id, content)
                inserted += 1
            except sqlite3.IntegrityError:
                if content:
                    con.execute(
                        """
                        UPDATE items
                        SET content=COALESCE(content, ?),
                            content_hash=COALESCE(content_hash, ?),
                            author=COALESCE(author, ?),
                            extractor=COALESCE(extractor, ?),
                            content_len=CASE WHEN COALESCE(content_len, 0) = 0 THEN ? ELSE content_len END,
                            extract_confidence=CASE WHEN COALESCE(extract_confidence, 0) = 0 THEN ? ELSE extract_confidence END,
                            status=CASE WHEN content IS NULL THEN 'extracted' ELSE status END,
                            failure_reason=NULL
                        WHERE id=?
                        """,
                        (content, content_hash, c.author, extractor, content_len, confidence, item_id),
                    )
                    write_text_artifact(item_id, content)
                pass
    return inserted


def enrich_new(limit: int = 30) -> int:
    RAW_HTML_DIR.mkdir(parents=True, exist_ok=True)
    EXTRACTED_TEXT_DIR.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            """
            SELECT id, url, title
            FROM items
            WHERE content IS NULL
               OR COALESCE(content_len, length(content), 0) < 500
               OR extractor IS NULL
               OR status LIKE 'extract_failed:%'
               OR published_at LIKE '%|%'
            ORDER BY discovered_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        count = 0
        for r in rows:
            try:
                html = fetch_url(r["url"])
                (RAW_HTML_DIR / f"{r['id']}.html").write_text(html, encoding="utf-8")
                result = extract_article(r["url"], html)
                if result.content:
                    content = result.content
                    title = result.title or r["title"]
                    published_at = normalize_date(result.published_at)
                    (EXTRACTED_TEXT_DIR / f"{r['id']}.txt").write_text(content, encoding="utf-8")
                    con.execute(
                        """
                        UPDATE items
                        SET title=?,
                            author=COALESCE(?, author),
                            published_at=CASE
                                WHEN published_at IS NULL OR published_at LIKE '%|%' THEN ?
                                ELSE published_at
                            END,
                            content=?,
                            content_hash=?,
                            summary_zh=NULL,
                            extractor=?,
                            content_len=?,
                            extract_confidence=?,
                            failure_reason=NULL,
                            status='extracted'
                        WHERE id=?
                        """,
                        (
                            title,
                            result.author,
                            published_at,
                            content,
                            sha256(content),
                            result.extractor,
                            len(content),
                            result.confidence,
                            r["id"],
                        ),
                    )
                    count += 1
                else:
                    con.execute(
                        """
                        UPDATE items
                        SET extractor=?,
                            content=NULL,
                            summary_zh=NULL,
                            content_len=0,
                            extract_confidence=?,
                            failure_reason=?,
                            status=?
                        WHERE id=?
                        """,
                        (
                            result.extractor,
                            result.confidence,
                            result.failure_reason,
                            f"extract_failed: {result.failure_reason}",
                            r["id"],
                        ),
                    )
            except Exception as exc:
                con.execute(
                    """
                    UPDATE items
                    SET status=?,
                        failure_reason=?,
                        content=CASE WHEN COALESCE(content_len, length(content), 0) < 500 THEN NULL ELSE content END,
                        summary_zh=CASE WHEN COALESCE(content_len, length(content), 0) < 500 THEN NULL ELSE summary_zh END,
                        content_len=CASE WHEN COALESCE(content_len, length(content), 0) < 500 THEN 0 ELSE content_len END,
                        extract_confidence=CASE WHEN COALESCE(content_len, length(content), 0) < 500 THEN 0 ELSE extract_confidence END
                    WHERE id=?
                    """,
                    (f"extract_failed: {exc}", str(exc), r["id"]),
                )
        return count


SUMMARY_KEYWORDS = [
    "6g",
    "3gpp",
    "release 21",
    "ran",
    "o-ran",
    "open ran",
    "ai-ran",
    "isac",
    "sensing",
    "spectrum",
    "patent",
    "sep",
    "standard",
    "standardization",
    "ntn",
]


def local_extractive_summary(title: str, content: str, max_points: int = 5) -> str:
    paragraphs = [p.strip() for p in re.split(r"\n{1,}", content) if len(p.strip()) >= 80]
    if not paragraphs and content.strip():
        paragraphs = [content.strip()]
    title_terms = {t.lower() for t in re.findall(r"[A-Za-z0-9-]{3,}", title)}
    scored: list[tuple[int, int, str]] = []
    for idx, paragraph in enumerate(paragraphs):
        lower = paragraph.lower()
        score = sum(lower.count(k) * 3 for k in SUMMARY_KEYWORDS)
        score += sum(2 for term in title_terms if term in lower)
        score += max(0, 4 - idx)
        scored.append((score, idx, paragraph))
    selected = sorted(sorted(scored, reverse=True)[:max_points], key=lambda item: item[1])
    bullets = []
    for _, _, paragraph in selected:
        paragraph = re.sub(r"\s+", " ", paragraph).strip()
        bullets.append(f"- {paragraph[:420]}")
    return "本地抽取式摘要，未经过 LLM 精炼。\n\n" + "\n".join(bullets)


def summarize_local(limit: int = 20) -> int:
    with sqlite3.connect(DB_PATH) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            """
            SELECT id, title, content
            FROM items
            WHERE content IS NOT NULL
              AND COALESCE(content_len, length(content), 0) >= 500
              AND summary_zh IS NULL
              AND status NOT LIKE 'extract_failed:%'
            ORDER BY COALESCE(published_at, discovered_at) DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        count = 0
        for r in rows:
            summary = local_extractive_summary(r["title"], r["content"] or "")
            con.execute("UPDATE items SET summary_zh=?, status='summarized_local' WHERE id=?", (summary, r["id"]))
            count += 1
        return count


def summarize_new(model: str = "gpt-4.1-mini", limit: int = 20) -> int:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key or OpenAI is None:
        print("OPENAI_API_KEY is not set; use local extractive summarization.")
        return summarize_local(limit)
    client = OpenAI(api_key=api_key)
    prompt = (ROOT / "prompts" / "item_summary_zh.md").read_text(encoding="utf-8")
    with sqlite3.connect(DB_PATH) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            """
            SELECT id, source_name, source_quality, title, url, published_at, content
            FROM items
            WHERE content IS NOT NULL
              AND COALESCE(content_len, length(content), 0) >= 500
              AND summary_zh IS NULL
              AND status NOT LIKE 'extract_failed:%'
            ORDER BY COALESCE(published_at, discovered_at) DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        count = 0
        for r in rows:
            content = (r["content"] or "")[:18000]
            user_msg = f"""
来源：{r['source_name']}（可信度等级 {r['source_quality']}）
标题：{r['title']}
链接：{r['url']}
发布时间：{r['published_at']}

正文：
{content}
""".strip()
            try:
                resp = client.chat.completions.create(
                    model=model,
                    messages=[{"role": "system", "content": prompt}, {"role": "user", "content": user_msg}],
                    temperature=0.2,
                )
                summary = resp.choices[0].message.content or ""
                con.execute("UPDATE items SET summary_zh=?, status='summarized' WHERE id=?", (summary, r["id"]))
                count += 1
            except Exception as exc:
                con.execute("UPDATE items SET status=? WHERE id=?", (f"summarize_failed: {exc}", r["id"]))
        return count


def render_weekly(days: int = 7, model: str = "gpt-4.1-mini") -> Path:
    since_expr = f"-{days} days"
    with sqlite3.connect(DB_PATH) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            """
            SELECT source_name, source_quality, title, url, published_at, summary_zh, snippet,
                   content, content_len, extractor, extract_confidence, failure_reason, status
            FROM items
            WHERE datetime(COALESCE(published_at, discovered_at)) >= datetime('now', ?)
            ORDER BY COALESCE(published_at, discovered_at) DESC
            """,
            (since_expr,),
        ).fetchall()
    data = []
    for row in rows:
        item = dict(row)
        content = item.pop("content") or ""
        item["content_preview"] = content[:1000]
        item["content_len"] = item.get("content_len") or len(content)
        data.append(item)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    date_tag = datetime.now().strftime("%Y%m%d")
    raw_path = OUTPUT_DIR / f"weekly_items_{date_tag}.json"
    raw_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    tpl = Template(
        """# 最近 {{ days }} 天通信/6G Blog 情报简报（自动草稿）

生成时间：{{ generated_at }}
条目数：{{ items|length }}

{% for item in items %}
## {{ item.title }}

- 来源：{{ item.source_name }}（{{ item.source_quality }}）
- 时间：{{ item.published_at or '未知' }}
- 链接：{{ item.url }}
- 状态：{{ item.status or 'unknown' }}
- 正文长度：{{ item.content_len or 0 }} 字符
- 抽取方式：{{ item.extractor or '未记录' }}
- 抽取置信度：{{ '%.2f'|format(item.extract_confidence or 0) }}
{% if item.failure_reason %}- 失败原因：{{ item.failure_reason }}
{% endif %}

{% if item.summary_zh %}
{{ item.summary_zh }}
{% elif item.content_preview %}
**正文预览（未生成摘要，截取前 1000 字）：**

{{ item.content_preview }}
{% else %}
未能生成摘要或正文。失败原因：{{ item.failure_reason or 'content 为空，抽取阶段未返回可读正文' }}
{% endif %}

{% endfor %}
"""
    )
    report = tpl.render(items=data, days=days, generated_at=now_iso())
    out_path = OUTPUT_DIR / f"weekly_report_{date_tag}.md"
    out_path.write_text(report, encoding="utf-8")
    return out_path


def export_csv() -> Path:
    import pandas as pd

    with sqlite3.connect(DB_PATH) as con:
        df = pd.read_sql_query(
            """
            SELECT source_name, source_quality, title, url, published_at, discovered_at,
                   status, content_len, extractor, extract_confidence, failure_reason
            FROM items
            ORDER BY COALESCE(published_at, discovered_at) DESC
            """,
            con,
        )
    out = OUTPUT_DIR / f"items_{datetime.now().strftime('%Y%m%d')}.csv"
    df.to_csv(out, index=False, encoding="utf-8-sig")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect and summarize telecom/6G intelligence sources.")
    parser.add_argument("command", choices=["collect", "enrich", "summarize", "weekly", "export", "run-all"])
    parser.add_argument("--config", default=str(ROOT / "config" / "sources.yml"))
    parser.add_argument("--limit", type=int, default=30)
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--model", default=os.getenv("OPENAI_MODEL", "gpt-4.1-mini"))
    args = parser.parse_args()

    init_db()

    if args.command in {"collect", "run-all"}:
        sources = load_sources(Path(args.config))
        all_candidates: list[Candidate] = []
        for s in sources:
            try:
                if s["type"] == "rss":
                    cands = collect_rss(s)
                elif s["type"] == "html_list":
                    cands = collect_html_list(s)
                else:
                    raise ValueError(f"Unsupported source type: {s['type']}")
                print(f"{s['id']}: {len(cands)} candidates")
                all_candidates.extend(cands)
            except Exception as exc:
                print(f"{s['id']} failed: {exc}")
        print(f"inserted: {upsert_candidates(all_candidates)}")

    if args.command in {"enrich", "run-all"}:
        print(f"enriched: {enrich_new(args.limit)}")

    if args.command in {"summarize", "run-all"}:
        print(f"summarized: {summarize_new(args.model, args.limit)}")

    if args.command in {"weekly", "run-all"}:
        print(f"weekly report: {render_weekly(args.days, args.model)}")

    if args.command in {"export", "run-all"}:
        print(f"csv: {export_csv()}")


if __name__ == "__main__":
    main()
