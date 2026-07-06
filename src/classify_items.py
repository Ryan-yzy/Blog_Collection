from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from openai import OpenAI
except Exception:  # pragma: no cover
    OpenAI = None


ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "intel.db"
OUTPUT_DIR = ROOT / "outputs"

LOCAL_RULE_NOTE = "本地规则生成，未经过 LLM 精炼。"

PRIMARY_CATEGORIES = [
    "产业与市场",
    "标准与产业组织",
    "技术观点",
    "监管与频谱",
    "公司战略与资本市场",
    "其他",
]

TECHNICAL_CATEGORIES = [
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

INDUSTRY_CATEGORIES = [
    "运营商部署与商业模式",
    "设备商战略",
    "芯片与算力产业",
    "低空经济 / 智慧交通 / 工业互联网等应用前景",
    "市场预测与投资分析",
    "地缘政治与供应链",
    "其他产业方向",
]

PRIMARY_KEYWORDS = {
    "监管与频谱": [
        "spectrum",
        "fcc",
        "ntia",
        "auction",
        "c-band",
        "midband",
        "wrc",
        "itu",
        "regulator",
        "licensed",
        "licensing",
        "频谱",
        "监管",
    ],
    "标准与产业组织": [
        "3gpp",
        "release 21",
        "rel-21",
        "release 20",
        "ran plenary",
        "sa plenary",
        "ct plenary",
        "work item",
        "study item",
        "tr ",
        "ts ",
        "o-ran alliance",
        "gsma",
        "standardization",
        "standards",
        "标准",
    ],
    "公司战略与资本市场": [
        "earnings",
        "revenue",
        "shares",
        "stock",
        "profit",
        "layoffs",
        "acquisition",
        "merger",
        "ipo",
        "capital",
        "strategy",
        "partnership",
        "deal",
        "投资",
        "资本",
    ],
    "产业与市场": [
        "operator",
        "deployment",
        "commercial",
        "business model",
        "market",
        "forecast",
        "trial",
        "customer",
        "supply chain",
        "geopolit",
        "产业",
        "市场",
        "运营商",
    ],
}

TECH_KEYWORDS = {
    "6G 空口与波形": ["waveform", "ofdm", "afdm", "otfs", "dft-s-ofdm", "air interface", "modulation", "channel coding"],
    "6G RAN 架构": ["ran architecture", "radio access", "cloud ran", "virtualized ran", "base station", "distributed unit", "centralized unit"],
    "O-RAN / Open RAN": ["o-ran", "open ran", "oran", "fronthaul", "near-rt ric", "non-rt ric", "e2 interface", "xapp", "rapp"],
    "AI-native / AI-RAN": ["ai-ran", "ai native", "ai-native", "nvidia", "gpu", "ran compute", "context-aware", "machine learning", "genai"],
    "通感一体化 / 网络感知 / ISAC": ["isac", "sensing", "integrated sensing", "network sensing", "network-based sensing", "radar", "positioning"],
    "频谱共享与覆盖增强": ["spectrum sharing", "coverage", "uplink", "power", "cell edge", "sub-thz", "terahertz", "c-band", "midband"],
    "核心网 / IMS / 业务平台": ["ims", "core network", "5gc", "sa ", "standalone", "roaming", "ct ", "voice", "api", "network slicing"],
    "安全与韧性": ["security", "cyber", "resilience", "resilient", "privacy", "zero trust", "threat", "attack"],
    "终端、芯片与射频": ["device", "handset", "chip", "chipset", "qualcomm", "mediatek", "rf", "radio frequency", "modem"],
    "NTN / 卫星通信": ["ntn", "satellite", "non-terrestrial", "direct-to-device", "leo", "space"],
}

INDUSTRY_KEYWORDS = {
    "运营商部署与商业模式": ["operator", "carrier", "deployment", "trial", "rollout", "commercial", "monetization", "business model"],
    "设备商战略": ["ericsson", "nokia", "samsung", "huawei", "zte", "vendor", "equipment", "radio portfolio"],
    "芯片与算力产业": ["qualcomm", "nvidia", "gpu", "chip", "chipset", "semiconductor", "compute", "accelerator"],
    "低空经济 / 智慧交通 / 工业互联网等应用前景": ["drone", "uav", "automotive", "transport", "factory", "industrial", "iot", "smart city"],
    "市场预测与投资分析": ["forecast", "market", "revenue", "capex", "opex", "investment", "survey", "analysis"],
    "地缘政治与供应链": ["china", "us", "europe", "geopolit", "sanction", "supply chain", "export control"],
}

RESEARCH_AREAS = {
    "6G": ["6g", "sixth generation"],
    "3GPP": ["3gpp", "release 21", "rel-21", "release 20", "ran plenary", "sa plenary", "ct plenary"],
    "RAN": ["ran", "radio access", "cloud ran", "virtualized ran"],
    "O-RAN": ["o-ran", "open ran", "fronthaul", "ric", "e2 interface"],
    "ISAC": ["isac", "sensing", "network sensing", "integrated sensing"],
    "标准专利": ["patent", "sep", "standard essential", "ipr", "license", "标准专利"],
    "频谱/覆盖": ["spectrum", "coverage", "power", "sub-thz", "c-band"],
    "AI-RAN": ["ai-ran", "ai native", "gpu", "ran compute", "nvidia"],
}

REGULATORY_HARD_KEYWORDS = [
    "fcc",
    "ntia",
    "auction",
    "wrc",
    "regulator",
    "regulatory",
    "licensed",
    "licensing",
    "spectrum policy",
    "itu-r",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean_space(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def load_recent_items(days: int, limit: int | None, db_path: Path) -> list[dict[str, Any]]:
    query = """
        SELECT id, source_id, source_name, source_quality, title, url, published_at,
               discovered_at, snippet, content, summary_zh, author, status,
               content_len, extractor, extract_confidence, failure_reason
        FROM items
        WHERE datetime(COALESCE(published_at, discovered_at)) >= datetime('now', ?)
        ORDER BY COALESCE(published_at, discovered_at) DESC
    """
    params: list[Any] = [f"-{days} days"]
    if limit:
        query += " LIMIT ?"
        params.append(limit)
    with sqlite3.connect(db_path) as con:
        con.row_factory = sqlite3.Row
        return [dict(row) for row in con.execute(query, params).fetchall()]


def score_keywords(text: str, keyword_map: dict[str, list[str]]) -> Counter[str]:
    lower = text.lower()
    scores: Counter[str] = Counter()
    for label, keywords in keyword_map.items():
        for keyword in keywords:
            if keyword.lower() in lower:
                scores[label] += 1
    return scores


def best_label(scores: Counter[str], fallback: str) -> tuple[str, int]:
    if not scores:
        return fallback, 0
    label, score = scores.most_common(1)[0]
    return label, score


def source_type_judgement(source_name: str, source_quality: str) -> str:
    lower = source_name.lower()
    if source_quality == "A":
        return "一手来源"
    if "ericsson" in lower:
        return "厂商观点"
    if "light reading" in lower:
        return "行业媒体"
    if "6g futures" in lower or "substack" in lower:
        return "独立分析 / 作者推断"
    return "作者推断"


def extract_key_points(summary: str, content: str, title: str, max_points: int = 5) -> list[str]:
    points: list[str] = []
    for line in summary.splitlines():
        line = clean_space(line.lstrip("-*• "))
        if len(line) >= 24 and not line.startswith("本地抽取式摘要"):
            points.append(line[:260])
        if len(points) >= max_points:
            break
    if len(points) < 3:
        sentences = re.split(r"(?<=[.!?。！？])\s+", clean_space(content))
        for sentence in sentences:
            if len(sentence) >= 60:
                points.append(sentence[:260])
            if len(points) >= max_points:
                break
    if not points:
        points.append(f"文章围绕“{title}”展开，正文未成功解析时仅能依据标题和 snippet 初步判断。")
    while len(points) < 3:
        points.append("需要回溯原文或一手资料确认细节。")
    return points[:max_points]


def build_local_summary(row: dict[str, Any], primary: str, technical: str | None, industry: str | None) -> str:
    existing = clean_space(row.get("summary_zh"))
    if existing:
        return row.get("summary_zh") or existing
    title = row.get("title") or "未命名文章"
    category = technical or industry or primary
    snippet = clean_space(row.get("snippet"))
    content = clean_space(row.get("content"))
    basis = snippet or content[:420] or "正文未成功解析，只能依据标题和链接信息进行初步判断。"
    return f"{LOCAL_RULE_NOTE}\n\n本文初步归入“{category}”。标题为“{title}”。判断依据：{basis[:520]}"


def matched_research_areas(text: str) -> list[str]:
    lower = text.lower()
    areas = []
    for area, keywords in RESEARCH_AREAS.items():
        if any(keyword.lower() in lower for keyword in keywords):
            areas.append(area)
    return areas


def why_it_matters(primary: str, technical: str | None, industry: str | None, areas: list[str]) -> str:
    if technical == "通感一体化 / 网络感知 / ISAC":
        return "该文直接关联 6G 网络感知和 ISAC，可能影响未来 RAN 功能、空口测量和标准专利布局。"
    if technical == "O-RAN / Open RAN":
        return "该文涉及开放接口和 RAN 解耦，对设备生态、互操作测试和标准组织博弈有参考价值。"
    if technical == "AI-native / AI-RAN":
        return "该文反映 AI 与 RAN 计算资源融合趋势，值得关注其对架构、算力调度和能耗的影响。"
    if primary == "标准与产业组织":
        return "该文可能指向 3GPP/O-RAN/GSMA 等组织的议题变化，需要回溯正式会议材料验证。"
    if primary == "监管与频谱":
        return "频谱和监管变化会直接约束 6G 频段选择、覆盖方案和商业部署节奏。"
    if industry:
        return "该文提供产业侧信号，有助于判断运营商、设备商或芯片算力生态对 6G 的投入方向。"
    if areas:
        return "该文命中研究关键词，可作为后续回溯标准、专利和厂商技术路线的线索。"
    return "该文可作为通信产业动态背景材料，但需要结合一手来源判断可信度。"


def relevance_to_research(areas: list[str], primary: str, technical: str | None) -> str:
    if not areas:
        return "与 6G、3GPP、RAN、O-RAN、ISAC 或标准专利的直接关系较弱，暂作为背景信息。"
    return f"相关方向：{', '.join(areas)}。建议结合“{technical or primary}”主题进一步追踪标准文稿、厂商白皮书和专利布局。"


def follow_up_actions(source_name: str, primary: str, technical: str | None, areas: list[str]) -> list[str]:
    actions = []
    if "3GPP" in areas or primary == "标准与产业组织":
        actions.append("回溯 3GPP TSG RAN / SA / CT meeting report，以及相关 RP / SP / CP / TR 文稿。")
    if "O-RAN" in areas or technical == "O-RAN / Open RAN":
        actions.append("查阅 O-RAN Alliance 规格、白皮书和 plugfest / test report。")
    if "ISAC" in areas:
        actions.append("检索 3GPP 6G/IMT-2030 中与 sensing、positioning、ISAC 相关的 study item。")
    if "频谱/覆盖" in areas or primary == "监管与频谱":
        actions.append("核验 FCC / NTIA / ITU / GSMA 关于频谱、拍卖和 WRC 议题的官方资料。")
    if "AI-RAN" in areas:
        actions.append("跟踪 AI-RAN Alliance、Nvidia、运营商 AI-RAN trial 和 RAN compute 架构材料。")
    if "ericsson" in source_name.lower():
        actions.append("回溯 Ericsson 官方博客、白皮书、标准化提案和公开技术报告。")
    if "light reading" in source_name.lower():
        actions.append("Light Reading 属于行业媒体，关键事实需要回溯厂商公告、运营商公告或标准组织资料。")
    if "6g futures" in source_name.lower():
        actions.append("6G Futures 属于独立分析，观点需与 3GPP 会议材料和厂商原文交叉验证。")
    if not actions:
        actions.append("保留原文链接，必要时回溯官方公告、会议报告或厂商材料。")
    return list(dict.fromkeys(actions))


def classify_local(row: dict[str, Any], llm_error: str | None = None) -> dict[str, Any]:
    content = row.get("content") or ""
    summary = row.get("summary_zh") or ""
    snippet = row.get("snippet") or ""
    headline_text = "\n".join([row.get("title") or "", summary[:1200], snippet])
    text = "\n".join([headline_text, content])

    primary_scores = score_keywords(headline_text, PRIMARY_KEYWORDS)
    tech_scores = score_keywords(text, TECH_KEYWORDS)
    industry_scores = score_keywords(text, INDUSTRY_KEYWORDS)
    lower_text = headline_text.lower()
    regulatory_hard_score = sum(1 for keyword in REGULATORY_HARD_KEYWORDS if keyword in lower_text)
    technical, tech_score = best_label(tech_scores, "其他技术方向")
    industry, industry_score = best_label(industry_scores, "其他产业方向")

    if regulatory_hard_score >= 1 and primary_scores["监管与频谱"] >= 1:
        primary = "监管与频谱"
        technical_category = None
        industry_category = None
    elif primary_scores["标准与产业组织"] >= 1:
        primary = "标准与产业组织"
        technical_category = technical if tech_score else None
        industry_category = None
    elif tech_score >= max(1, industry_score):
        primary = "技术观点"
        technical_category = technical
        industry_category = None
    elif primary_scores["监管与频谱"] >= 2 and tech_score == 0:
        primary = "监管与频谱"
        technical_category = None
        industry_category = None
    elif primary_scores["公司战略与资本市场"] >= 2 and industry_score <= 1:
        primary = "公司战略与资本市场"
        technical_category = None
        industry_category = None
    elif industry_score or primary_scores["产业与市场"]:
        primary = "产业与市场"
        technical_category = None
        industry_category = industry
    else:
        primary = "其他"
        technical_category = None
        industry_category = None

    research_text = "\n".join([headline_text, content[:2500]])
    areas = matched_research_areas(research_text)
    content_len = int(row.get("content_len") or len(content))
    source_type = source_type_judgement(row.get("source_name") or "", row.get("source_quality") or "")
    classification_basis = "content+summary" if content_len >= 500 else "title+snippet"
    confidence = "high" if content_len >= 1500 and (tech_score + industry_score + sum(primary_scores.values())) >= 3 else "medium"
    if content_len < 500:
        confidence = "low"

    summary_zh = build_local_summary(row, primary, technical_category, industry_category)
    key_points = extract_key_points(summary_zh, content or snippet, row.get("title") or "")
    focus_score = len(areas) * 3 + tech_score * 2 + primary_scores["标准与产业组织"] * 3 + primary_scores["监管与频谱"]
    if primary == "技术观点":
        focus_score += 2
    if source_type in {"厂商观点", "一手来源"}:
        focus_score += 1

    note = f"{LOCAL_RULE_NOTE} "
    if content_len < 500:
        note += "正文未成功解析，分类主要依据标题、链接和 snippet。"
    else:
        note += "分类依据标题、摘要和已抽取正文。"
    if llm_error:
        note += f" LLM 分类失败后回退本地规则：{llm_error}"

    return {
        "id": row.get("id"),
        "source_name": row.get("source_name"),
        "source_quality": row.get("source_quality"),
        "title": row.get("title"),
        "url": row.get("url"),
        "published_at": row.get("published_at"),
        "author": row.get("author"),
        "status": row.get("status"),
        "content_len": content_len,
        "extractor": row.get("extractor"),
        "extract_confidence": row.get("extract_confidence"),
        "failure_reason": row.get("failure_reason"),
        "content_status": "正文已解析" if content_len >= 500 else "正文未成功解析",
        "primary_category": primary,
        "technical_category": technical_category,
        "industry_category": industry_category,
        "summary_zh": summary_zh,
        "key_points": key_points,
        "why_it_matters": why_it_matters(primary, technical_category, industry_category, areas),
        "relevance_to_my_research": relevance_to_research(areas, primary, technical_category),
        "matched_research_areas": areas,
        "source_type_judgement": source_type,
        "fact_or_opinion_note": source_fact_note(source_type),
        "confidence": confidence,
        "follow_up_actions": follow_up_actions(row.get("source_name") or "", primary, technical_category, areas),
        "classification_method": "local_rules",
        "classification_note": note,
        "classification_basis": classification_basis,
        "focus_score": focus_score,
    }


def source_fact_note(source_type: str) -> str:
    if source_type == "一手来源":
        return "可作为事实线索，但仍需结合原始规范、公告或会议材料确认。"
    if source_type == "厂商观点":
        return "厂商官方观点，适合跟踪技术路线和标准倾向，但商业表述需要交叉验证。"
    if source_type == "行业媒体":
        return "行业媒体报道，不是正式标准来源；事实信息应回溯厂商、运营商或标准组织原文。"
    if source_type == "独立分析 / 作者推断":
        return "独立作者分析，适合发现议题和判断逻辑，但不能直接当作标准事实。"
    return "作者观点或二手信息，需要进一步验证。"


def classify_with_llm(row: dict[str, Any], model: str) -> dict[str, Any]:
    if OpenAI is None or not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY is not set")
    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    content = clean_space(row.get("content"))[:9000]
    summary = clean_space(row.get("summary_zh"))
    prompt = {
        "task": "请对通信/6G Blog 做中文结构化分类。只输出 JSON。",
        "primary_categories": PRIMARY_CATEGORIES,
        "technical_categories": TECHNICAL_CATEGORIES,
        "industry_categories": INDUSTRY_CATEGORIES,
        "required_fields": [
            "primary_category",
            "technical_category",
            "industry_category",
            "summary_zh",
            "key_points",
            "why_it_matters",
            "relevance_to_my_research",
            "source_type_judgement",
            "confidence",
            "follow_up_actions",
        ],
        "constraints": [
            "key_points 为 3-5 条中文要点。",
            "Light Reading 和 6G Futures 不是正式标准来源，需标注二手/分析性质。",
            "区分事实信息和作者观点。",
        ],
    }
    user = {
        "source_name": row.get("source_name"),
        "source_quality": row.get("source_quality"),
        "title": row.get("title"),
        "url": row.get("url"),
        "published_at": row.get("published_at"),
        "author": row.get("author"),
        "status": row.get("status"),
        "content_len": row.get("content_len"),
        "summary_zh": summary,
        "snippet": clean_space(row.get("snippet")),
        "content_excerpt": content,
    }
    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": json.dumps(prompt, ensure_ascii=False)},
            {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
        ],
        response_format={"type": "json_object"},
        temperature=0.1,
    )
    parsed = json.loads(response.choices[0].message.content or "{}")
    local = classify_local(row)
    local.update(
        {
            "primary_category": normalize_choice(parsed.get("primary_category"), PRIMARY_CATEGORIES, local["primary_category"]),
            "technical_category": normalize_optional_choice(parsed.get("technical_category"), TECHNICAL_CATEGORIES),
            "industry_category": normalize_optional_choice(parsed.get("industry_category"), INDUSTRY_CATEGORIES),
            "summary_zh": clean_space(parsed.get("summary_zh")) or local["summary_zh"],
            "key_points": parsed.get("key_points") if isinstance(parsed.get("key_points"), list) else local["key_points"],
            "why_it_matters": clean_space(parsed.get("why_it_matters")) or local["why_it_matters"],
            "relevance_to_my_research": clean_space(parsed.get("relevance_to_my_research")) or local["relevance_to_my_research"],
            "source_type_judgement": clean_space(parsed.get("source_type_judgement")) or local["source_type_judgement"],
            "confidence": normalize_choice(parsed.get("confidence"), ["high", "medium", "low"], local["confidence"]),
            "follow_up_actions": parsed.get("follow_up_actions")
            if isinstance(parsed.get("follow_up_actions"), list)
            else local["follow_up_actions"],
            "classification_method": "llm",
            "classification_note": "LLM 结构化分类生成。",
        }
    )
    if local["primary_category"] != "技术观点":
        local["technical_category"] = None
    if local["primary_category"] != "产业与市场":
        local["industry_category"] = None
    return local


def normalize_choice(value: Any, choices: list[str], fallback: str) -> str:
    text = clean_space(str(value)) if value else ""
    return text if text in choices else fallback


def normalize_optional_choice(value: Any, choices: list[str]) -> str | None:
    text = clean_space(str(value)) if value else ""
    return text if text in choices else None


def classify_rows(rows: list[dict[str, Any]], model: str, no_llm: bool) -> tuple[list[dict[str, Any]], str]:
    api_key_available = bool(os.getenv("OPENAI_API_KEY") and OpenAI is not None)
    mode = "llm" if api_key_available and not no_llm else "local_rules"
    out = []
    for row in rows:
        if mode == "llm":
            try:
                out.append(classify_with_llm(row, model))
                continue
            except Exception as exc:
                out.append(classify_local(row, llm_error=str(exc)))
                continue
        out.append(classify_local(row))
    return out, mode


def write_json(items: list[dict[str, Any]], days: int, mode: str, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    date_tag = datetime.now().strftime("%Y%m%d")
    payload = {
        "generated_at": now_iso(),
        "days": days,
        "classification_mode": mode,
        "note": None if mode == "llm" else LOCAL_RULE_NOTE,
        "item_count": len(items),
        "items": items,
    }
    path = output_dir / f"classified_items_{date_tag}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def write_csv(items: list[dict[str, Any]], output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    date_tag = datetime.now().strftime("%Y%m%d")
    path = output_dir / f"classified_items_{date_tag}.csv"
    fields = [
        "source_name",
        "source_quality",
        "title",
        "url",
        "published_at",
        "author",
        "status",
        "content_len",
        "primary_category",
        "technical_category",
        "industry_category",
        "source_type_judgement",
        "confidence",
        "summary_zh",
        "key_points",
        "why_it_matters",
        "relevance_to_my_research",
        "follow_up_actions",
        "classification_method",
        "classification_note",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for item in items:
            row = dict(item)
            row["key_points"] = " | ".join(item.get("key_points") or [])
            row["follow_up_actions"] = " | ".join(item.get("follow_up_actions") or [])
            writer.writerow({field: row.get(field) for field in fields})
    return path


def print_stats(items: list[dict[str, Any]], json_path: Path, csv_path: Path) -> None:
    primary = Counter(item.get("primary_category") for item in items)
    tech = Counter(item.get("technical_category") for item in items if item.get("technical_category"))
    sources = Counter(item.get("source_name") for item in items)
    extracted = sum(1 for item in items if (item.get("content_len") or 0) >= 500)
    print(f"items: {len(items)}")
    print(f"content_extracted: {extracted}")
    print(f"sources: {dict(sources)}")
    print(f"primary_categories: {dict(primary)}")
    print(f"technical_categories: {dict(tech)}")
    print(f"json: {json_path}")
    print(f"csv: {csv_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Classify recent telecom/6G blog items.")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--db", default=str(DB_PATH))
    parser.add_argument("--output-dir", default=str(OUTPUT_DIR))
    parser.add_argument("--model", default=os.getenv("OPENAI_MODEL", "gpt-4.1-mini"))
    parser.add_argument("--no-llm", action="store_true", help="Force local rules even if OPENAI_API_KEY is available.")
    args = parser.parse_args()

    rows = load_recent_items(args.days, args.limit, Path(args.db))
    items, mode = classify_rows(rows, args.model, args.no_llm)
    json_path = write_json(items, args.days, mode, Path(args.output_dir))
    csv_path = write_csv(items, Path(args.output_dir))
    print_stats(items, json_path, csv_path)
    if mode != "llm":
        print(LOCAL_RULE_NOTE)


if __name__ == "__main__":
    main()
