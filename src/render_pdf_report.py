from __future__ import annotations

import argparse
import asyncio
import html as html_lib
import json
import os
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import markdown


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "outputs"

TECHNICAL_ORDER = [
    "6G 空口与波形",
    "6G RAN 架构",
    "O-RAN / Open RAN",
    "AI-native / AI-RAN",
    "通感一体化 / 网络感知 / ISAC",
    "频谱共享与覆盖增强",
    "核心网 / IMS / 业务平台",
    "安全与韧性",
    "终端、芯片与射频",
    "NTN / 卫星通信",
    "其他技术方向",
]

INDUSTRY_ORDER = [
    "运营商部署与商业模式",
    "设备商战略",
    "芯片与算力产业",
    "低空经济 / 智慧交通 / 工业互联网等应用前景",
    "市场预测与投资分析",
    "地缘政治与供应链",
    "其他产业方向",
]

STANDARD_FOCUS = [
    "3GPP Release 21",
    "RAN / SA / CT",
    "O-RAN",
    "6G 时间表",
    "迁移架构",
    "标准组织中的产业博弈",
]

RESEARCH_CLUE_ORDER = [
    "标准专利",
    "ISAC",
    "RAN",
    "O-RAN",
    "频谱/覆盖",
    "AI-RAN",
    "3GPP",
    "6G",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean_space(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def md_escape(text: Any) -> str:
    text = clean_space(text)
    return text.replace("|", "\\|")


def latest_classified(output_dir: Path) -> Path:
    files = sorted(output_dir.glob("classified_items_*.json"))
    if not files:
        raise FileNotFoundError(f"No classified_items_*.json found under {output_dir}")
    return files[-1]


def date_tag_from_path(path: Path) -> str:
    match = re.search(r"(\d{8})", path.name)
    return match.group(1) if match else datetime.now().strftime("%Y%m%d")


def load_payload(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return {"generated_at": now_iso(), "days": 30, "classification_mode": "unknown"}, data
    return data, data.get("items", [])


def count_by(items: list[dict[str, Any]], key: str) -> Counter[str]:
    return Counter(clean_space(item.get(key)) or "未分类" for item in items)


def grouped(items: list[dict[str, Any]], key: str) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        out[clean_space(item.get(key)) or "未分类"].append(item)
    return out


def category_label(item: dict[str, Any]) -> str:
    primary = clean_space(item.get("primary_category")) or "未分类"
    if primary == "技术观点" and item.get("technical_category"):
        return f"{primary} / {item['technical_category']}"
    if primary == "产业与市场" and item.get("industry_category"):
        return f"{primary} / {item['industry_category']}"
    return primary


def source_distribution(items: list[dict[str, Any]]) -> str:
    counts = count_by(items, "source_name")
    names = ["Ericsson Blog", "Light Reading - 6G", "6G Futures"]
    parts = [f"{name}: {counts.get(name, 0)}" for name in names]
    other = sum(count for name, count in counts.items() if name not in names)
    if other:
        parts.append(f"其他: {other}")
    return "；".join(parts)


def format_counter(counter: Counter[str]) -> str:
    if not counter:
        return "无"
    return "；".join(f"{key}: {value}" for key, value in counter.most_common())


def top_items(items: list[dict[str, Any]], count: int = 10) -> list[dict[str, Any]]:
    return sorted(
        items,
        key=lambda item: (
            int(item.get("focus_score") or 0),
            int(item.get("content_len") or 0),
            clean_space(item.get("title")),
        ),
        reverse=True,
    )[:count]


def sentence(text: str, max_len: int = 180) -> str:
    text = clean_space(text)
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "…"


def summary_excerpt(item: dict[str, Any], max_len: int = 520) -> str:
    summary = clean_space(item.get("summary_zh"))
    if summary:
        return sentence(summary, max_len)
    if item.get("content_len", 0) and item.get("content_len", 0) >= 500:
        return "已有正文但尚无摘要。"
    return "正文未成功解析，以下分类主要依据标题、链接和 snippet。"


def bullet_list(values: list[str], limit: int | None = None) -> list[str]:
    out = []
    for value in values[: limit or len(values)]:
        if clean_space(value):
            out.append(f"- {md_escape(value)}")
    return out


def item_card(item: dict[str, Any], include_actions: bool = True) -> str:
    title = md_escape(item.get("title") or "未命名文章")
    url = clean_space(item.get("url"))
    source = md_escape(item.get("source_name"))
    published = md_escape(item.get("published_at") or "未知")
    author = md_escape(item.get("author") or "未提取")
    content_status = md_escape(item.get("content_status") or item.get("status") or "未知")
    failure = clean_space(item.get("failure_reason"))
    lines = [
        f"### [{title}]({url})",
        "",
        f"- 来源：{source}；发布时间：{published}；作者：{author}",
        f"- 分类：{md_escape(category_label(item))}",
        f"- 来源判断：{md_escape(item.get('source_type_judgement'))}；置信度：{md_escape(item.get('confidence'))}",
        f"- 正文状态：{content_status}；正文长度：{int(item.get('content_len') or 0)}；抽取方式：{md_escape(item.get('extractor') or '未记录')}",
    ]
    if failure:
        lines.append(f"- 失败原因：{md_escape(failure)}")
    lines.extend(
        [
            "",
            f"**摘要**：{md_escape(summary_excerpt(item))}",
            "",
            "**要点**：",
        ]
    )
    lines.extend(bullet_list([str(point) for point in item.get("key_points") or []], 5))
    lines.extend(
        [
            "",
            f"**为什么重要**：{md_escape(item.get('why_it_matters'))}",
            "",
            f"**与我的研究相关性**：{md_escape(item.get('relevance_to_my_research'))}",
            "",
            f"**事实/观点边界**：{md_escape(item.get('fact_or_opinion_note'))}",
        ]
    )
    if include_actions:
        lines.extend(["", "**建议回溯**："])
        lines.extend(bullet_list([str(action) for action in item.get("follow_up_actions") or []], 4))
    return "\n".join(lines)


def direction_summary(category: str, items: list[dict[str, Any]]) -> str:
    count = len(items)
    sources = format_counter(count_by(items, "source_name"))
    if category == "通感一体化 / 网络感知 / ISAC":
        return f"本方向共有 {count} 篇，重点看网络感知、ISAC 与 RAN/空口测量的连接。来源分布：{sources}。"
    if category == "O-RAN / Open RAN":
        return f"本方向共有 {count} 篇，重点看开放接口、RAN 解耦和生态互操作。来源分布：{sources}。"
    if category == "AI-native / AI-RAN":
        return f"本方向共有 {count} 篇，重点看 AI 进入 RAN 架构、算力调度和能耗管理。来源分布：{sources}。"
    if category == "频谱共享与覆盖增强":
        return f"本方向共有 {count} 篇，重点看频谱、覆盖、功率和部署约束。来源分布：{sources}。"
    return f"本方向共有 {count} 篇。来源分布：{sources}。"


def research_clues(items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        for area in item.get("matched_research_areas") or []:
            out[area].append(item)
    return out


def render_markdown(payload: dict[str, Any], items: list[dict[str, Any]]) -> str:
    days = payload.get("days", 30)
    mode = clean_space(payload.get("classification_mode")) or "unknown"
    local_note = payload.get("note")
    total = len(items)
    extracted = sum(1 for item in items if int(item.get("content_len") or 0) >= 500)
    classified = sum(1 for item in items if item.get("primary_category"))
    primary_counts = count_by(items, "primary_category")
    technical_items = [item for item in items if item.get("technical_category")]
    technical_counts = count_by(technical_items, "technical_category")
    top = top_items(items, 10)
    industry_groups = grouped([item for item in items if item.get("primary_category") == "产业与市场"], "industry_category")
    standard_items = [item for item in items if item.get("primary_category") == "标准与产业组织"]
    tech_groups = grouped(technical_items, "technical_category")
    company_items = [item for item in items if item.get("primary_category") == "公司战略与资本市场"]
    other_items = [item for item in items if item.get("primary_category") in {"监管与频谱", "其他"}]
    clues = research_clues(items)

    lines = [
        f"# 最近 {days} 天通信 / 6G Blog 分类简报",
        "",
        f"生成时间：{now_iso()}",
        "",
    ]
    if local_note or mode != "llm":
        lines.extend([f"> {md_escape(local_note or '本地规则生成，未经过 LLM 精炼。')}", ""])

    lines.extend(
        [
            "## 1. 总览",
            "",
            f"- 共收集 {total} 篇",
            f"- 成功解析正文 {extracted} 篇",
            f"- 成功分类 {classified} 篇",
            f"- 来源分布：{md_escape(source_distribution(items))}",
            f"- 一级分类分布：{md_escape(format_counter(primary_counts))}",
            f"- 技术方向分布：{md_escape(format_counter(technical_counts))}",
            "",
        ]
    )

    lines.extend(["## 2. 本期最值得关注的 5-10 篇文章", ""])
    for idx, item in enumerate(top, start=1):
        lines.extend(
            [
                f"### {idx}. [{md_escape(item.get('title'))}]({clean_space(item.get('url'))})",
                "",
                f"- 来源：{md_escape(item.get('source_name'))}",
                f"- 分类：{md_escape(category_label(item))}",
                f"- 一句话结论：{md_escape(sentence(item.get('why_it_matters') or summary_excerpt(item), 160))}",
                f"- 为什么值得读：{md_escape(item.get('relevance_to_my_research'))}",
                f"- 来源性质：{md_escape(item.get('source_type_judgement'))}，不是正式标准来源时需回溯一手资料。",
                "",
            ]
        )

    lines.extend(["## 3. 产业与市场类", ""])
    for category in INDUSTRY_ORDER:
        group = industry_groups.get(category, [])
        if not group:
            continue
        lines.extend([f"### {category}", "", f"本子类共有 {len(group)} 篇。", ""])
        for item in group:
            lines.extend([item_card(item), ""])
    if company_items:
        lines.extend(["### 公司战略与资本市场", "", f"本子类共有 {len(company_items)} 篇，主要用于跟踪厂商和资本市场信号。", ""])
        for item in company_items:
            lines.extend([item_card(item), ""])
    regulatory_items = [item for item in other_items if item.get("primary_category") == "监管与频谱"]
    if regulatory_items:
        lines.extend(["### 监管与频谱", "", f"本子类共有 {len(regulatory_items)} 篇，频谱信息需要回溯 FCC / NTIA / ITU / GSMA 等官方来源。", ""])
        for item in regulatory_items:
            lines.extend([item_card(item), ""])

    lines.extend(["## 4. 标准与产业组织类", ""])
    lines.extend(["重点关注："])
    lines.extend(f"- {focus}" for focus in STANDARD_FOCUS)
    lines.append("")
    if standard_items:
        for item in standard_items:
            lines.extend([item_card(item), ""])
    else:
        lines.extend(["本期没有被一级分类规则归入“标准与产业组织”的文章；但相关线索会在第 6 节继续汇总。", ""])

    lines.extend(["## 5. 技术观点类", ""])
    for category in TECHNICAL_ORDER:
        group = tech_groups.get(category, [])
        if not group:
            continue
        lines.extend([f"### {category}", "", direction_summary(category, group), ""])
        for item in group:
            lines.extend([item_card(item), ""])

    uncategorized = [item for item in other_items if item.get("primary_category") == "其他"]
    if uncategorized:
        lines.extend(["### 其他分类文章", "", f"本组共有 {len(uncategorized)} 篇，暂未命中强技术/产业/标准关键词。", ""])
        for item in uncategorized:
            lines.extend([item_card(item), ""])

    lines.extend(["## 6. 和我的研究 / 标准专利相关的线索", ""])
    for area in RESEARCH_CLUE_ORDER:
        group = clues.get(area, [])
        if not group:
            continue
        lines.extend([f"### {area}", ""])
        for item in sorted(group, key=lambda x: int(x.get("focus_score") or 0), reverse=True)[:12]:
            lines.append(f"- [{md_escape(item.get('title'))}]({clean_space(item.get('url'))}) - {md_escape(category_label(item))} - {md_escape(item.get('source_type_judgement'))}")
        lines.append("")
    if not any(clues.values()):
        lines.extend(["本期没有明显命中 6G / 3GPP / RAN / O-RAN / ISAC / 标准专利关键词的文章。", ""])

    lines.extend(
        [
            "## 7. 待回溯验证的信息",
            "",
            "以下来源用于确认事实信息，尤其适用于 Light Reading 和 6G Futures 这类行业媒体或独立分析来源：",
            "",
            "- 3GPP meeting report",
            "- 3GPP RP / SP / CP / TR 文稿",
            "- Ericsson / Nokia / Qualcomm / Samsung 官方博客、白皮书和公告",
            "- O-RAN Alliance 规格、白皮书和测试报告",
            "- FCC / NTIA / ITU / GSMA 等官方资料",
            "",
        ]
    )
    return "\n".join(lines).strip() + "\n"


def markdown_to_html(markdown_text: str, title: str) -> str:
    body = markdown.markdown(markdown_text, extensions=["extra", "sane_lists", "toc"])
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>{html_lib.escape(title)}</title>
  <style>
    @page {{
      size: A4;
      margin: 18mm 16mm 20mm 16mm;
    }}
    body {{
      color: #17202a;
      font-family: "Microsoft YaHei", "Noto Sans CJK SC", "PingFang SC", "SimSun", Arial, sans-serif;
      font-size: 11.2pt;
      line-height: 1.62;
      background: #ffffff;
    }}
    h1 {{
      color: #101820;
      font-size: 25pt;
      line-height: 1.2;
      margin: 0 0 12pt;
      border-bottom: 2px solid #1f6feb;
      padding-bottom: 8pt;
    }}
    h2 {{
      color: #10395f;
      font-size: 17pt;
      margin-top: 22pt;
      padding-top: 6pt;
      border-top: 1px solid #d6dee8;
      break-after: avoid;
    }}
    h3 {{
      color: #24364b;
      font-size: 13.5pt;
      margin-top: 15pt;
      break-after: avoid;
    }}
    p, li {{
      overflow-wrap: anywhere;
    }}
    a {{
      color: #0757a8;
      text-decoration: none;
    }}
    blockquote {{
      margin: 10pt 0;
      padding: 8pt 10pt;
      border-left: 4px solid #1f6feb;
      background: #f4f8ff;
      color: #2f4158;
    }}
    ul {{
      margin-top: 4pt;
      margin-bottom: 8pt;
      padding-left: 18pt;
    }}
    strong {{
      color: #111827;
    }}
    code {{
      font-family: Consolas, monospace;
      background: #f3f4f6;
      padding: 1px 3px;
      border-radius: 3px;
    }}
  </style>
</head>
<body>
{body}
</body>
</html>
"""


def write_outputs(markdown_text: str, html_text: str, date_tag: str, output_dir: Path) -> tuple[Path, Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    md_path = output_dir / f"blog_classified_report_{date_tag}.md"
    html_path = output_dir / f"blog_classified_report_{date_tag}.html"
    pdf_path = output_dir / f"blog_classified_report_{date_tag}.pdf"
    md_path.write_text(markdown_text, encoding="utf-8")
    html_path.write_text(html_text, encoding="utf-8")
    return md_path, html_path, pdf_path


def render_pdf_playwright(html_text: str, pdf_path: Path) -> None:
    from playwright.sync_api import sync_playwright

    try:
        asyncio.get_event_loop().set_exception_handler(lambda _loop, _context: None)
    except Exception:
        pass
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content(html_text, wait_until="load")
        page.pdf(
            path=str(pdf_path),
            format="A4",
            print_background=True,
            margin={"top": "18mm", "right": "16mm", "bottom": "20mm", "left": "16mm"},
        )
        browser.close()


def reportlab_inline(markdown_text: str) -> str:
    placeholders: list[str] = []

    def replace_link(match: re.Match[str]) -> str:
        label = html_lib.escape(match.group(1))
        url = html_lib.escape(match.group(2), quote=True)
        placeholders.append(f'<a href="{url}">{label}</a>')
        return f"@@LINK{len(placeholders) - 1}@@"

    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", replace_link, markdown_text)
    text = html_lib.escape(text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", text)
    for idx, placeholder in enumerate(placeholders):
        text = text.replace(f"@@LINK{idx}@@", placeholder)
    return text


def render_pdf_reportlab(items: list[dict[str, Any]], pdf_path: Path, title: str, markdown_text: str | None = None) -> None:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

    font_name = "STSong-Light"
    font_candidates = [
        ("ReportCN", Path("C:/Windows/Fonts/Deng.ttf")),
        ("ReportCN", Path("C:/Windows/Fonts/simhei.ttf")),
        ("ReportCN", Path("C:/Windows/Fonts/NotoSansSC-VF.ttf")),
    ]
    for candidate_name, candidate_path in font_candidates:
        if not candidate_path.exists():
            continue
        try:
            pdfmetrics.registerFont(TTFont(candidate_name, str(candidate_path)))
            font_name = candidate_name
            break
        except Exception:
            continue
    if font_name == "STSong-Light":
        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    styles = getSampleStyleSheet()
    for style in styles.byName.values():
        style.fontName = font_name
        style.wordWrap = "CJK"
    styles.add(ParagraphStyle(name="CNTitle", parent=styles["Title"], fontName=font_name, fontSize=22, leading=28, spaceAfter=12))
    styles.add(ParagraphStyle(name="CNHeading", parent=styles["Heading2"], fontName=font_name, fontSize=15, leading=20, textColor=colors.HexColor("#10395f"), spaceBefore=12, spaceAfter=6))
    styles.add(ParagraphStyle(name="CNSubheading", parent=styles["Heading3"], fontName=font_name, fontSize=12.5, leading=17, textColor=colors.HexColor("#24364b"), spaceBefore=8, spaceAfter=4))
    styles.add(ParagraphStyle(name="CNBody", parent=styles["BodyText"], fontName=font_name, fontSize=10.2, leading=15.5, spaceAfter=4))
    styles.add(ParagraphStyle(name="CNBullet", parent=styles["BodyText"], fontName=font_name, fontSize=10.0, leading=15, leftIndent=12, firstLineIndent=-8, spaceAfter=2))
    styles.add(ParagraphStyle(name="CNQuote", parent=styles["BodyText"], fontName=font_name, fontSize=10.0, leading=15, leftIndent=8, borderColor=colors.HexColor("#1f6feb"), borderWidth=1, borderPadding=5, backColor=colors.HexColor("#f4f8ff"), spaceAfter=6))

    doc = SimpleDocTemplate(
        str(pdf_path),
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=18 * mm,
        bottomMargin=20 * mm,
    )
    story = []
    if markdown_text:
        for raw_line in markdown_text.splitlines():
            line = raw_line.rstrip()
            if not line:
                story.append(Spacer(1, 5))
                continue
            if line.startswith("# "):
                story.append(Paragraph(reportlab_inline(line[2:]), styles["CNTitle"]))
            elif line.startswith("## "):
                story.append(Paragraph(reportlab_inline(line[3:]), styles["CNHeading"]))
            elif line.startswith("### "):
                story.append(Paragraph(reportlab_inline(line[4:]), styles["CNSubheading"]))
            elif line.startswith("> "):
                story.append(Paragraph(reportlab_inline(line[2:]), styles["CNQuote"]))
            elif line.startswith("- "):
                story.append(Paragraph("&bull; " + reportlab_inline(line[2:]), styles["CNBullet"]))
            else:
                story.append(Paragraph(reportlab_inline(line), styles["CNBody"]))
    else:
        story = [Paragraph(html_lib.escape(title), styles["CNTitle"]), Spacer(1, 8)]
        story.append(Paragraph("Playwright 不可用，当前 PDF 使用 reportlab 降级生成。链接仍保留为可点击的原文链接。", styles["CNBody"]))
        story.append(PageBreak())
        for item in items:
            title_text = html_lib.escape(clean_space(item.get("title")))
            url = html_lib.escape(clean_space(item.get("url")), quote=True)
            source = html_lib.escape(clean_space(item.get("source_name")))
            category = html_lib.escape(category_label(item))
            story.append(Paragraph(f'<a href="{url}">{title_text}</a>', styles["CNSubheading"]))
            story.append(Paragraph(f"来源：{source}；分类：{category}", styles["CNBody"]))
            story.append(Spacer(1, 8))
    doc.build(story)


def render_pdf(html_text: str, markdown_text: str, items: list[dict[str, Any]], pdf_path: Path, title: str, engine: str = "auto") -> str:
    if engine == "reportlab":
        render_pdf_reportlab(items, pdf_path, title, markdown_text)
        return "reportlab"
    if engine == "playwright":
        render_pdf_playwright(html_text, pdf_path)
        return "playwright"
    if os.name == "nt" and os.getenv("CODEX_SHELL"):
        print("Playwright skipped in Codex Windows sandbox; using reportlab fallback.")
        render_pdf_reportlab(items, pdf_path, title, markdown_text)
        return "reportlab_fallback"
    try:
        render_pdf_playwright(html_text, pdf_path)
        return "playwright"
    except Exception as exc:
        print(f"Playwright PDF generation failed, falling back to reportlab: {exc}")
        render_pdf_reportlab(items, pdf_path, title, markdown_text)
        return "reportlab_fallback"


def main() -> None:
    parser = argparse.ArgumentParser(description="Render classified telecom/6G blog report to Markdown, HTML, and PDF.")
    parser.add_argument("--input", default=None, help="Path to classified_items_YYYYMMDD.json")
    parser.add_argument("--latest", action="store_true", help="Use the latest outputs/classified_items_*.json")
    parser.add_argument("--output-dir", default=str(OUTPUT_DIR))
    parser.add_argument("--pdf-engine", choices=["auto", "playwright", "reportlab"], default="auto")
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    if args.latest or not args.input:
        input_path = latest_classified(output_dir)
    else:
        input_path = Path(args.input)

    payload, items = load_payload(input_path)
    date_tag = date_tag_from_path(input_path)
    title = f"最近 {payload.get('days', 30)} 天通信 / 6G Blog 分类简报"
    markdown_text = render_markdown(payload, items)
    html_text = markdown_to_html(markdown_text, title)
    md_path, html_path, pdf_path = write_outputs(markdown_text, html_text, date_tag, output_dir)
    pdf_engine = render_pdf(html_text, markdown_text, items, pdf_path, title, args.pdf_engine)

    print(f"markdown: {md_path}")
    print(f"html: {html_path}")
    print(f"pdf: {pdf_path}")
    print(f"pdf_engine: {pdf_engine}")


if __name__ == "__main__":
    main()
