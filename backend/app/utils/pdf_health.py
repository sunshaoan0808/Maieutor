"""PDF 文字层体检：判断「能不能直接抽、要不要修字、要不要 OCR」。

背景（这本 460 页教材踩过的坑）：
1. PDF 自带 /ToUnicode 映射表错位时，pypdf / PDFium / pdfminer 抽出来的文本会**同一批字一起错**，
   换库救不了——因为大家读的是同一张坏表。
2. 这类排版文件常把字形剥离（I 只有几十个字形有轮廓），靠阅读器替换系统字体才能显示，
   所以「页面看起来正常」不等于「文字层正确」。
3. 真正需要 OCR 的只有「文字层缺失/整页图像」的情况；文字层完整时用「坏字映射表 + LLM 校正」
   成本低几个数量级，而且不会引入 OCR 新错。

本模块只做判断和修复，不碰数据库：
  report = analyze_pdf(path, content)   # -> dict（可直接 JSON 落库）
  text, stats = repair_content(content)  # 按人工核对过的映射表修错字

判定阈值来自实测：好正文坏字率 ~0.1%，坏映射 PDF 0.1%~2%，图像页 >60%。
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

CJK = re.compile(r"[\u4e00-\u9fff]")
MAP_CANDIDATES = (
    Path(__file__).resolve().parents[2] / "scripts" / "pdf_glyph_fix_map.json",
    Path(__file__).resolve().parents[1] / "data" / "pdf_glyph_fix_map.json",
)

# 坏字率阈值（分母为该 PDF 的全部汉字数）
THRESHOLD_OK = 0.003
THRESHOLD_OCR = 0.15
# 页级：一页汉字少于这个数且页面有图 → 视为图像页
PAGE_EMPTY_CHARS = 20
IMAGE_ONLY_RATIO_OCR = 0.6


def load_map() -> tuple[list[tuple[str, str]], dict[str, str]]:
    """返回 (phrases, chars)。phrases 长串优先。"""
    for path in MAP_CANDIDATES:
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            phrases = [(a, b) for a, b in raw.get("phrase", []) if a != b]
            phrases.sort(key=lambda kv: -len(kv[0]))
            chars = {k: v for k, v in raw.get("char", {}).items() if k != v}
            return phrases, chars
    return [], {}


@lru_cache(maxsize=1)
def _common_char_probe():
    """返回判定「这个字是否常用」的函数。有 jieba 用词频表，否则退回 GB2312 可编码性。"""
    try:
        import jieba  # type: ignore

        jieba.initialize()  # 词典懒加载：不显式初始化时 FREQ 是空的
        freq = jieba.dt.FREQ

        def is_common(ch: str) -> bool:
            return freq.get(ch, 0) > 0

        return is_common, "jieba"

    except Exception:
        def is_common(ch: str) -> bool:
            try:
                ch.encode("gb2312")
                return True
            except UnicodeEncodeError:
                return False

        return is_common, "gb2312"


def analyze_text(content: Optional[str]) -> dict[str, Any]:
    """字符层质量：坏字（非常用字）占比 + 映射表可命中量。"""
    text = content or ""
    han = CJK.findall(text)
    is_common, source = _common_char_probe()
    bad: dict[str, int] = {}
    for ch in han:
        if not is_common(ch):
            bad[ch] = bad.get(ch, 0) + 1
    total_han = len(han)
    rare_hits = sum(bad.values())

    phrases, chars = load_map()
    map_hits = 0
    for a, _ in phrases:
        map_hits += text.count(a)
    for a in chars:
        map_hits += text.count(a)

    samples = []
    for ch, n in sorted(bad.items(), key=lambda kv: -kv[1])[:12]:
        idx = text.find(ch)
        ctx = text[max(0, idx - 10): idx + 11].replace("\n", " ").replace("\u3000", " ")
        samples.append({"char": ch, "count": n, "context": ctx})

    return {
        "chars": len(text),
        "han_chars": total_han,
        "rare_chars": len(bad),
        "rare_hits": rare_hits,
        "rare_ratio": round(rare_hits / total_han, 5) if total_han else 0.0,
        "map_hits": map_hits,
        "common_lexicon": source,
        "samples": samples,
    }


def analyze_pages(path: Path, sample: int = 0) -> dict[str, Any]:
    """页级：汉字数分布 + 图像页占比。

    sample>0 时按等间距抽 sample 页（上传请求里用，460 页全扫要 17s，抽样 40 页 ~1.5s）。
    """
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    pages = list(reader.pages)
    total_pages = len(pages)
    sampled = False
    if sample and total_pages > sample:
        step = total_pages / sample
        pages = [pages[int(i * step)] for i in range(sample)]
        sampled = True
    counts: list[tuple[int, int]] = []  # (汉字数, 图片数)
    for page in pages:
        try:
            txt = page.extract_text() or ""
        except Exception:
            txt = ""
        han = len(CJK.findall(txt))
        try:
            res = page.get("/Resources") or {}
            xobj = res.get("/XObject") if hasattr(res, "get") else None
            imgs = 0
            if xobj:
                for obj in xobj.get_object().values():
                    try:
                        if obj.get_object().get("/Subtype") == "/Image":
                            imgs += 1
                    except Exception:
                        continue
        except Exception:
            imgs = 0
        counts.append((han, imgs))

    total = len(counts)
    tiny = [c for c in counts if c[0] < PAGE_EMPTY_CHARS]
    image_only = [c for c in counts if c[0] < PAGE_EMPTY_CHARS and c[1] > 0]
    han_per_page = sorted(c[0] for c in counts)
    median = han_per_page[len(han_per_page) // 2] if han_per_page else 0
    return {
        "pages": total_pages,
        "sampled": sampled,
        "median_han_per_page": median,
        "sparse_pages": len(tiny),
        "image_only_pages": len(image_only),
        "image_only_ratio": round(len(image_only) / total, 4) if total else 0.0,
    }


def analyze_fonts(path: Path, deep: bool = False) -> dict[str, Any]:
    """字体层：是否真嵌字形、是否 Identity 序号、有无 ToUnicode。

    stripped = 字形流很小（bytes/glyph 极低）或（deep）真实轮廓比例极低。
    被剥离时：显示靠阅读器换字体，取字靠 ToUnicode，所以 ToUnicode 一错就整批错。
    """
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    seen: set[str] = set()
    fonts: list[dict[str, Any]] = []
    for page in reader.pages:
        try:
            res = page.get("/Resources")
            fd = res.get_object().get("/Font") if res else None
        except Exception:
            fd = None
        if not fd:
            continue
        for _, ref in fd.get_object().items():
            try:
                font = ref.get_object()
            except Exception:
                continue
            name = str(font.get("/BaseFont", "?"))
            key = f"{name}:{id(font)}"
            if key in seen:
                continue
            seen.add(key)
            desc = font.get("/FontDescriptor")
            desc = desc.get_object() if desc else {}
            stream_len = 0
            for tag in ("/FontFile", "/FontFile2", "/FontFile3"):
                s = desc.get(tag) if desc else None
                if s is not None:
                    try:
                        stream_len = len(s.get_object().get_data())
                    except Exception:
                        stream_len = 0
                    break
            csi = font.get("/CIDSystemInfo")
            ordering = ""
            if csi:
                try:
                    ordering = str(csi.get_object().get("/Ordering", ""))
                except Exception:
                    ordering = ""
            entry = {
                "base_font": name,
                "subtype": str(font.get("/Subtype", "")),
                "ordering": ordering,
                "has_to_unicode": "/ToUnicode" in font,
                "font_bytes": stream_len,
            }
            if deep and stream_len:
                entry["outline_ratio"] = _outline_ratio(font)
            fonts.append(entry)

    stripped = 0
    for f in fonts:
        if f["subtype"] == "/Type0" and not f["ordering"].lower().startswith("adobe"):
            if f["font_bytes"] < 40_000:  # 28562 字形真嵌 >1MB
                stripped += 1
    return {
        "fonts": fonts[:12],
        "font_count": len(fonts),
        "stripped_fonts": stripped,
        "identity_ordering": sum(
            1 for f in fonts if f["subtype"] == "/Type0" and not f["ordering"].lower().startswith("adobe")
        ),
    }


def _outline_ratio(font) -> Optional[float]:
    """深检：真实轮廓字形占比（需要 fontTools，缺失时返回 None）。"""
    try:
        from fontTools.ttLib import TTFont
        import io

        desc = font.get("/FontDescriptor")
        desc = desc.get_object() if desc else {}
        for tag in ("/FontFile2", "/FontFile3"):
            s = desc.get(tag) if desc else None
            if s is None:
                continue
            data = s.get_object().get_data()
            tt = TTFont(io.BytesIO(data), lazy=False)
            if "glyf" not in tt:
                return None
            glyf = tt["glyf"]
            order = tt.getGlyphOrder()
            filled = sum(1 for g in order if getattr(glyf[g], "numberOfContours", 0) != 0)
            return round(filled / max(1, len(order)), 5)
    except Exception:
        return None
    return None


def analyze_pdf(
    path: Optional[Path],
    content: Optional[str],
    deep: bool = False,
    page_sample: int = 0,
) -> dict[str, Any]:
    """总报告。verdict 决定后续动作：

    - ok                 文字层健康，直接入库
    - repair_with_map    有坏字但映射表能修，自动修（不重跑 OCR）
    - needs_review       坏字超阈值且映射表修不动，建议 LLM 定向校正/人工核
    - ocr_recommended    文字层缺失或大面积图像页，才值得上 OCR
    """
    report: dict[str, Any] = {"verdict": "ok", "actions": []}
    report["text"] = analyze_text(content)
    if path is not None and path.exists():
        try:
            report["pages"] = analyze_pages(path, sample=page_sample)
        except Exception as exc:
            report["pages"] = {"error": str(exc)[:200]}
        try:
            report["fonts"] = analyze_fonts(path, deep=deep)
        except Exception as exc:
            report["fonts"] = {"error": str(exc)[:200]}

    text = report["text"]
    pages = report.get("pages") or {}
    ratio = text["rare_ratio"]
    image_ratio = pages.get("image_only_ratio", 0.0)

    if text["han_chars"] < 200 and image_ratio > 0.3:
        report["verdict"] = "ocr_recommended"
        report["actions"].append("文字层几乎为空且多为图像页：按页渲染 + OCR（低并发，先试 5 页估时）")
    elif image_ratio >= IMAGE_ONLY_RATIO_OCR:
        report["verdict"] = "ocr_recommended"
        report["actions"].append(f"{int(image_ratio * 100)}% 页面无文字层：OCR 兜底，其余页走文本层")
    elif ratio > THRESHOLD_OCR:
        report["verdict"] = "ocr_recommended"
        report["actions"].append(f"坏字率 {ratio:.2%} 过高，映射表覆盖不足：先抽样 OCR 做真值对照")
    elif ratio > THRESHOLD_OK and text["map_hits"] >= 3:
        report["verdict"] = "repair_with_map"
        report["actions"].append(f"坏字率 {ratio:.2%}，映射表可命中 {text['map_hits']} 处：自动修复后重建投影")
    elif ratio > THRESHOLD_OK:
        report["verdict"] = "needs_review"
        report["actions"].append(f"坏字率 {ratio:.2%} 但映射表无命中：LLM 定向校正或人工核（勿全本 OCR）")
    else:
        report["actions"].append(f"坏字率 {ratio:.2%}，在容差内：直接入库")

    fonts = report.get("fonts") or {}
    if fonts.get("stripped_fonts"):
        report["actions"].append(
            f"{fonts['stripped_fonts']} 个字体的字形被剥离（显示依赖阅读器换字体）："
            "前端预渲染页图需在服务端装中文字体，安卓端注意字体替换导致的字宽差异"
        )
    return report


def repair_content(content: str) -> tuple[str, dict[str, Any]]:
    """按映射表修错字。phrase 先（被顶替的是常用字，必须带上下文），char 后（字形本身非法）。"""
    phrases, chars = load_map()
    out = content
    hits: list[dict[str, Any]] = []
    for bad, good in phrases:
        n = out.count(bad)
        if n:
            out = out.replace(bad, good)
            hits.append({"from": bad, "to": good, "count": n, "kind": "phrase"})
    for bad, good in chars.items():
        n = out.count(bad)
        if n:
            out = out.translate(str.maketrans({bad: good}))
            hits.append({"from": bad, "to": good, "count": n, "kind": "char"})
    return out, {"rules": len(hits), "total": sum(h["count"] for h in hits), "hits": hits[:40]}


def to_json(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, separators=(",", ":"))
