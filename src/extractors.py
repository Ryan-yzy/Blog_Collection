from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import trafilatura
from bs4 import BeautifulSoup

try:
    from readability import Document
except Exception:  # pragma: no cover
    Document = None


MIN_CONTENT_CHARS = 500
NOISE_RE = re.compile(
    r"cookie|subscribe|newsletter|advert|ad-|promo|related|share|social|"
    r"breadcrumb|footer|header|nav|login|modal|paywall",
    re.I,
)
BLOCKER_PATTERNS = [
    (re.compile(r"just a moment|cf-browser-verification|enable javascript and cookies", re.I), "cloudflare_or_javascript_challenge"),
    (re.compile(r"login required|sign in to continue|subscribe to continue|paywall", re.I), "paywall_or_login_required"),
]


@dataclass
class ExtractResult:
    title: str | None
    author: str | None
    published_at: str | None
    content: str
    extractor: str
    confidence: float
    failure_reason: str | None = None


def extract_article(url: str, html: str) -> ExtractResult:
    domain = urlparse(url).netloc.lower()
    parsers = []
    if "ericsson.com" in domain:
        parsers.append(_parse_ericsson)
    elif "lightreading.com" in domain:
        parsers.append(_parse_lightreading)
    elif "substack.com" in domain:
        parsers.append(_parse_substack)
    parsers.extend([_parse_trafilatura, _parse_readability, _parse_bs_article])

    blocker_reason = _detect_blocker(html)
    failures: list[str] = []
    for parser in parsers:
        result = parser(url, html)
        if result.content and len(result.content) >= MIN_CONTENT_CHARS and not result.failure_reason:
            return result
        if result.failure_reason:
            failures.append(f"{result.extractor}: {result.failure_reason}")
        elif result.content:
            failures.append(f"{result.extractor}: extracted content too short ({len(result.content)} chars)")

    title = _best_title(BeautifulSoup(html, "html.parser"))
    reason = blocker_reason or "; ".join(failures[-3:]) or "no article content found"
    return ExtractResult(title, None, None, "", "none", 0.0, reason)


def clean_text(text: str) -> str:
    text = text.replace("\xa0", " ")
    lines: list[str] = []
    seen_consecutive = None
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if not line:
            continue
        lower = line.lower()
        if lower in {"advertisement", "related", "related articles", "subscribe now!", "like what you're reading?"}:
            continue
        if line == seen_consecutive:
            continue
        lines.append(line)
        seen_consecutive = line
    return "\n".join(lines).strip()


def _parse_ericsson(url: str, html: str) -> ExtractResult:
    soup = BeautifulSoup(html, "html.parser")
    title = _first_text(soup, ["h1", "meta[property='og:title']", "title"])
    author = _meta_content(soup, "author")
    published_at = _first_text(soup, [".meta-data-wrap"])
    parts = []
    for selector in [".preamble", ".main-holder > .row > .xs-12.md-12.meta-holder", "main"]:
        for node in soup.select(selector):
            text = _node_text(node)
            if text and text not in parts:
                parts.append(text)
        if sum(len(p) for p in parts) >= MIN_CONTENT_CHARS:
            break
    content = clean_text("\n\n".join(parts))
    return _finalize(title, author, published_at, content, "ericsson_html", 0.92)


def _parse_lightreading(url: str, html: str) -> ExtractResult:
    soup = BeautifulSoup(html, "html.parser")
    jsonld = _article_jsonld(soup)
    title = _first_text(soup, ["[data-testid='article-default-title']", "h1", "meta[property='og:title']", "title"])
    if not title and jsonld:
        title = _as_str(jsonld.get("headline"))
    author = _author_from_jsonld(jsonld) if jsonld else None
    published_at = _as_str(jsonld.get("datePublished")) if jsonld else _meta_content(soup, "article:published_time")

    parts = []
    for selector in [".ArticleBase-HeaderSummary", "[data-testid='article-base-body']", ".ArticleBase-Body", "article"]:
        node = soup.select_one(selector)
        if node:
            text = _node_text(node)
            if text:
                parts.append(text)
    content = clean_text("\n\n".join(parts))
    return _finalize(title, author, published_at, content, "lightreading_html", 0.9)


def _parse_substack(url: str, html: str) -> ExtractResult:
    soup = BeautifulSoup(html, "html.parser")
    jsonld = _article_jsonld(soup)
    title = _first_text(soup, ["h1.post-title", "h1", "meta[property='og:title']", "title"])
    if not title and jsonld:
        title = _as_str(jsonld.get("headline"))
    author = _author_from_jsonld(jsonld) if jsonld else _meta_content(soup, "author")
    published_at = _as_str(jsonld.get("datePublished")) if jsonld else _meta_content(soup, "article:published_time")
    parts = []
    for selector in ["article", ".available-content", ".markup", ".body"]:
        node = soup.select_one(selector)
        if node:
            text = _node_text(node)
            if text:
                parts.append(text)
    content = clean_text("\n\n".join(parts))
    return _finalize(title, author, published_at, content, "substack_html", 0.88)


def _parse_trafilatura(url: str, html: str) -> ExtractResult:
    extracted = trafilatura.extract(
        html,
        url=url,
        include_comments=False,
        include_tables=True,
        favor_precision=True,
        output_format="txt",
    )
    content = clean_text(extracted or "")
    return _finalize(None, None, None, content, "trafilatura", 0.75)


def _parse_readability(url: str, html: str) -> ExtractResult:
    if Document is None:
        return ExtractResult(None, None, None, "", "readability", 0.0, "readability-lxml is not installed")
    try:
        doc = Document(html)
        title = doc.short_title()
        summary_html = doc.summary(html_partial=True)
        soup = BeautifulSoup(summary_html, "html.parser")
        content = _node_text(soup)
        return _finalize(title, None, None, content, "readability", 0.68)
    except Exception as exc:
        return ExtractResult(None, None, None, "", "readability", 0.0, str(exc))


def _parse_bs_article(url: str, html: str) -> ExtractResult:
    soup = BeautifulSoup(html, "html.parser")
    title = _best_title(soup)
    candidates = soup.select("article, main, [role='main'], body")
    best = ""
    for node in candidates:
        text = _node_text(node)
        if len(text) > len(best):
            best = text
    return _finalize(title, None, None, best, "beautifulsoup_article_main", 0.5)


def _finalize(
    title: str | None,
    author: str | None,
    published_at: str | None,
    content: str,
    extractor: str,
    base_confidence: float,
) -> ExtractResult:
    content = clean_text(content)
    if not content:
        return ExtractResult(title, author, published_at, "", extractor, 0.0, "no content extracted")
    if len(content) < MIN_CONTENT_CHARS:
        return ExtractResult(title, author, published_at, content, extractor, 0.2, f"content too short ({len(content)} chars)")
    confidence = min(base_confidence, 0.55 + min(len(content), 5000) / 10000)
    return ExtractResult(title, author, published_at, content, extractor, round(confidence, 2), None)


def _node_text(node: Any) -> str:
    soup = BeautifulSoup(str(node), "html.parser")
    _remove_noise(soup)
    return clean_text(soup.get_text("\n", strip=True))


def _remove_noise(soup: BeautifulSoup) -> None:
    for tag in soup(["script", "style", "noscript", "iframe", "svg", "form", "button", "nav", "footer", "header"]):
        tag.decompose()
    for tag in list(soup.find_all(True)):
        tag_attrs = tag.attrs or {}
        attrs = " ".join(
            str(value)
            for key, value in tag_attrs.items()
            if key in {"class", "id", "aria-label", "data-testid", "data-component"}
        )
        if attrs and NOISE_RE.search(attrs):
            tag.decompose()


def _best_title(soup: BeautifulSoup) -> str | None:
    return _first_text(soup, ["h1", "meta[property='og:title']", "title"])


def _first_text(soup: BeautifulSoup, selectors: list[str]) -> str | None:
    for selector in selectors:
        node = soup.select_one(selector)
        if not node:
            continue
        if node.name == "meta":
            value = node.get("content")
        else:
            value = node.get_text(" ", strip=True)
        value = clean_text(value or "")
        if value:
            return value
    return None


def _meta_content(soup: BeautifulSoup, name: str) -> str | None:
    selectors = [
        f"meta[name='{name}']",
        f"meta[property='{name}']",
        f"meta[property='article:{name}']",
    ]
    for selector in selectors:
        node = soup.select_one(selector)
        if node and node.get("content"):
            return str(node["content"]).strip()
    return None


def _article_jsonld(soup: BeautifulSoup) -> dict[str, Any] | None:
    for script in soup.find_all("script", type="application/ld+json"):
        text = script.string or script.get_text()
        if not text:
            continue
        try:
            data = json.loads(text)
        except Exception:
            continue
        for obj in _walk_jsonld(data):
            obj_type = obj.get("@type")
            types = obj_type if isinstance(obj_type, list) else [obj_type]
            if any(t in {"Article", "NewsArticle", "BlogPosting"} for t in types):
                return obj
    return None


def _walk_jsonld(data: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if isinstance(data, dict):
        out.append(data)
        graph = data.get("@graph")
        if isinstance(graph, list):
            for item in graph:
                out.extend(_walk_jsonld(item))
    elif isinstance(data, list):
        for item in data:
            out.extend(_walk_jsonld(item))
    return out


def _author_from_jsonld(data: dict[str, Any] | None) -> str | None:
    if not data:
        return None
    author = data.get("author")
    if isinstance(author, list):
        names = [_as_str(a.get("name") if isinstance(a, dict) else a) for a in author]
        return ", ".join(name for name in names if name)
    if isinstance(author, dict):
        return _as_str(author.get("name"))
    return _as_str(author)


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    text = clean_text(str(value))
    return text or None


def _detect_blocker(html: str) -> str | None:
    head = html[:20000]
    for pattern, reason in BLOCKER_PATTERNS:
        if pattern.search(head):
            return reason
    return None
