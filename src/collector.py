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
import trafilatura
import yaml
from bs4 import BeautifulSoup
from dateutil import parser as date_parser
from jinja2 import Template
from tenacity import retry, stop_after_attempt, wait_exponential

try:
    from openai import OpenAI
except Exception:  # pragma: no cover
    OpenAI = None

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "intel.db"
OUTPUT_DIR = ROOT / "outputs"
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


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def canonical_url(url: str) -> str:
    parsed = urlparse(url)
    path = parsed.path.rstrip("/") or "/"
    return parsed._replace(path=path, query="", fragment="").geturl()


def load_sources(path: Path) -> list[dict[str, Any]]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["sources"]


@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=8))
def fetch_url(url: str) -> str:
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "en,zh-CN;q=0.9,zh;q=0.8"}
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
                status TEXT DEFAULT 'new'
            )
            """
        )
        con.execute("CREATE INDEX IF NOT EXISTS idx_items_date ON items(published_at)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_items_source ON items(source_id)")


def keyword_match(text: str, keywords: list[str]) -> bool:
    if not keywords:
        return True
    t = text.lower()
    return any(k.lower() in t for k in keywords)


def collect_rss(source: dict[str, Any]) -> list[Candidate]:
    feed = feedparser.parse(source["feed_url"])
    out: list[Candidate] = []
    for e in feed.entries:
        title = getattr(e, "title", "").strip()
        url = canonical_url(getattr(e, "link", "").strip())
        if not title or not url:
            continue
        snippet = BeautifulSoup(getattr(e, "summary", ""), "html.parser").get_text(" ", strip=True)
        text_for_filter = f"{title} {snippet}"
        if not keyword_match(text_for_filter, source.get("keywords", [])):
            continue
        published = None
        for key in ("published", "updated"):
            value = getattr(e, key, None)
            if value:
                try:
                    published = date_parser.parse(value).isoformat()
                except Exception:
                    published = value
                break
        out.append(Candidate(source["id"], source["name"], source.get("quality", ""), title, url, published, snippet))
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


def extract_content(url: str) -> tuple[str, str | None]:
    html = fetch_url(url)
    extracted = trafilatura.extract(
        html,
        url=url,
        include_comments=False,
        include_tables=True,
        favor_precision=True,
        output_format="txt",
    )
    if extracted and len(extracted.strip()) > 300:
        return extracted.strip(), None
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else None
    body = soup.get_text("\n", strip=True)
    body = re.sub(r"\n{3,}", "\n\n", body)
    return body[:50000], title


def upsert_candidates(candidates: list[Candidate]) -> int:
    inserted = 0
    with sqlite3.connect(DB_PATH) as con:
        for c in candidates:
            item_id = sha256(canonical_url(c.url))[:16]
            try:
                con.execute(
                    """
                    INSERT INTO items
                    (id, source_id, source_name, source_quality, title, url, published_at, discovered_at, snippet)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (item_id, c.source_id, c.source_name, c.source_quality, c.title, canonical_url(c.url), c.published_at, now_iso(), c.snippet),
                )
                inserted += 1
            except sqlite3.IntegrityError:
                pass
    return inserted


def enrich_new(limit: int = 30) -> int:
    with sqlite3.connect(DB_PATH) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT id, url, title FROM items WHERE content IS NULL ORDER BY discovered_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        count = 0
        for r in rows:
            try:
                content, extracted_title = extract_content(r["url"])
                title = extracted_title or r["title"]
                con.execute(
                    "UPDATE items SET title=?, content=?, content_hash=?, status='extracted' WHERE id=?",
                    (title, content, sha256(content), r["id"]),
                )
                count += 1
            except Exception as exc:
                con.execute("UPDATE items SET status=? WHERE id=?", (f"extract_failed: {exc}", r["id"]))
        return count


def summarize_new(model: str = "gpt-4.1-mini", limit: int = 20) -> int:
    if OpenAI is None:
        raise RuntimeError("openai package not available")
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        print("OPENAI_API_KEY is not set; skip LLM summarization.")
        return 0
    client = OpenAI(api_key=api_key)
    prompt = (ROOT / "prompts" / "item_summary_zh.md").read_text(encoding="utf-8")
    with sqlite3.connect(DB_PATH) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            """
            SELECT id, source_name, source_quality, title, url, published_at, content
            FROM items
            WHERE content IS NOT NULL AND summary_zh IS NULL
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
            SELECT source_name, source_quality, title, url, published_at, summary_zh, snippet
            FROM items
            WHERE datetime(COALESCE(published_at, discovered_at)) >= datetime('now', ?)
            ORDER BY COALESCE(published_at, discovered_at) DESC
            """,
            (since_expr,),
        ).fetchall()
    data = [dict(r) for r in rows]
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    date_tag = datetime.now().strftime("%Y%m%d")
    raw_path = OUTPUT_DIR / f"weekly_items_{date_tag}.json"
    raw_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    if os.getenv("OPENAI_API_KEY") and OpenAI is not None and data:
        client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
        prompt = (ROOT / "prompts" / "weekly_report_zh.md").read_text(encoding="utf-8")
        payload = json.dumps(data, ensure_ascii=False)[:50000]
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": prompt}, {"role": "user", "content": payload}],
            temperature=0.25,
        )
        report = resp.choices[0].message.content or ""
    else:
        tpl = Template(
            """# 本周通信标准与产业情报简报（自动草稿）

{% for item in items %}
## {{ item.title }}

- 来源：{{ item.source_name }}（{{ item.source_quality }}）
- 时间：{{ item.published_at or '未知' }}
- 链接：{{ item.url }}

{{ item.summary_zh or item.snippet or '尚未生成摘要。' }}

{% endfor %}
"""
        )
        report = tpl.render(items=data)
    out_path = OUTPUT_DIR / f"weekly_report_{date_tag}.md"
    out_path.write_text(report, encoding="utf-8")
    return out_path


def export_csv() -> Path:
    import pandas as pd

    with sqlite3.connect(DB_PATH) as con:
        df = pd.read_sql_query(
            """
            SELECT source_name, source_quality, title, url, published_at, discovered_at, status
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
