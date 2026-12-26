"""Public scholarly search and open-access PDF fetching.

Uses OpenAlex (metadata + open-access locations) with an arXiv fallback.
Every outbound request goes through the public-web client, which pins public
DNS addresses and rejects private/loopback targets, including redirects.
"""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from urllib.parse import urlencode, urljoin, urlsplit

from app.utils.outbound_transport import create_public_web_client
from app.utils.outbound_url import validate_public_web_url

OPENALEX_URL = "https://api.openalex.org/works"
ARXIV_URL = "https://export.arxiv.org/api/query"
MAX_REDIRECTS = 3
_ATOM = "{http://www.w3.org/2005/Atom}"
_ARXIV = "{http://arxiv.org/schemas/atom}"


class PaperSearchError(RuntimeError):
    """Scholarly search upstream failed in a user-presentable way."""


class PaperFetchError(RuntimeError):
    """PDF download failed after a valid, public URL was selected."""


def _clean_text(value: object, limit: int = 0) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit] if limit else text


def _abstract_from_inverted_index(index: object) -> str:
    if not isinstance(index, dict):
        return ""
    positioned: list[tuple[int, str]] = []
    for word, positions in index.items():
        if not isinstance(positions, list):
            continue
        for position in positions:
            if isinstance(position, int):
                positioned.append((position, str(word)))
    positioned.sort(key=lambda item: item[0])
    return _clean_text(" ".join(word for _, word in positioned), 1500)


def _strip_doi(value: object) -> str:
    doi = _clean_text(value).lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if doi.startswith(prefix):
            doi = doi[len(prefix):]
    return doi or ""


def normalize_openalex_work(work: dict) -> dict | None:
    title = _clean_text(work.get("display_name"), 300)
    if not title:
        return None
    authors: list[str] = []
    for authorship in work.get("authorships") or []:
        author = authorship.get("author") if isinstance(authorship, dict) else None
        name = _clean_text((author or {}).get("display_name"), 120)
        if name:
            authors.append(name)
        if len(authors) >= 8:
            break

    best = work.get("best_oa_location") or {}
    pdf_url = _clean_text(best.get("pdf_url"))
    landing_url = _clean_text(best.get("landing_page_url"))
    if not pdf_url:
        for location in work.get("locations") or []:
            if isinstance(location, dict) and location.get("pdf_url"):
                pdf_url = _clean_text(location.get("pdf_url"))
                break

    primary = work.get("primary_location") or {}
    venue = _clean_text((primary.get("source") or {}).get("display_name"), 160)
    doi = _strip_doi(work.get("doi"))
    if not landing_url:
        landing_url = _clean_text(primary.get("landing_page_url")) or (
            f"https://doi.org/{doi}" if doi else ""
        )
    raw_id = str(work.get("id") or "")
    open_access = work.get("open_access") or {}
    return {
        "paper_id": raw_id.rsplit("/", 1)[-1] if "/" in raw_id else raw_id,
        "title": title,
        "authors": authors,
        "year": work.get("publication_year"),
        "venue": venue or None,
        "doi": doi or None,
        "abstract": _abstract_from_inverted_index(work.get("abstract_inverted_index")) or None,
        "cited_by_count": int(work.get("cited_by_count") or 0),
        "is_oa": bool(open_access.get("is_oa") or pdf_url),
        "pdf_url": pdf_url or None,
        "landing_url": landing_url or None,
        "source": "openalex",
    }


def normalize_arxiv_entry(entry: ET.Element) -> dict | None:
    title = _clean_text(entry.findtext(f"{_ATOM}title"), 300)
    if not title:
        return None
    authors: list[str] = []
    for author in entry.findall(f"{_ATOM}author"):
        name = _clean_text(author.findtext(f"{_ATOM}name"), 120)
        if name:
            authors.append(name)
    paper_id = _clean_text(entry.findtext(f"{_ATOM}id"))
    if "/abs/" in paper_id:
        paper_id = paper_id.rsplit("/abs/", 1)[-1]
    pdf_url = ""
    landing_url = ""
    for link in entry.findall(f"{_ATOM}link"):
        href = _clean_text(link.get("href"))
        if link.get("title") == "pdf" and href:
            pdf_url = href
        elif link.get("rel") == "alternate" and href:
            landing_url = href
    if not pdf_url and landing_url:
        pdf_url = landing_url.replace("/abs/", "/pdf/")
    doi = _strip_doi(entry.findtext(f"{_ARXIV}doi"))
    published = _clean_text(entry.findtext(f"{_ATOM}published"))
    year_match = re.match(r"(\d{4})", published)
    return {
        "paper_id": paper_id,
        "title": title,
        "authors": authors[:8],
        "year": int(year_match.group(1)) if year_match else None,
        "venue": "arXiv",
        "doi": doi or None,
        "abstract": _clean_text(entry.findtext(f"{_ATOM}summary"), 1500) or None,
        "cited_by_count": 0,
        "is_oa": True,
        "pdf_url": pdf_url or None,
        "landing_url": landing_url or None,
        "source": "arxiv",
    }


def _dedupe(candidates: list[dict], limit: int) -> list[dict]:
    seen: set[str] = set()
    result: list[dict] = []
    for candidate in candidates:
        key = (candidate.get("doi") or "").lower() or re.sub(
            r"[^a-z0-9]+", "", (candidate.get("title") or "").lower()
        )
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(candidate)
        if len(result) >= limit:
            break
    return result


async def _search_openalex(query: str, limit: int) -> list[dict]:
    params = {
        "search": query,
        "per-page": max(1, min(limit, 25)),
        "select": (
            "id,doi,display_name,publication_year,authorships,primary_location,"
            "locations,best_oa_location,open_access,abstract_inverted_index,"
            "cited_by_count"
        ),
    }
    api_key = os.environ.get("OPENALEX_API_KEY", "").strip()
    if api_key:
        params["api_key"] = api_key
    url = f"{OPENALEX_URL}?{urlencode(params)}"
    try:
        async with create_public_web_client(timeout=20) as client:
            response = await client.get(url)
            response.raise_for_status()
            payload = response.json()
    except Exception as exc:  # noqa: BLE001 - wrap upstream failures
        raise PaperSearchError(f"OpenAlex 搜索失败: {exc}") from exc
    results = payload.get("results") if isinstance(payload, dict) else None
    normalized = [normalize_openalex_work(item) for item in (results or []) if isinstance(item, dict)]
    return [item for item in normalized if item]


async def _search_arxiv(query: str, limit: int) -> list[dict]:
    params = {
        "search_query": f"all:{query}",
        "start": 0,
        "max_results": max(1, min(limit, 25)),
    }
    url = f"{ARXIV_URL}?{urlencode(params)}"
    try:
        async with create_public_web_client(timeout=20) as client:
            response = await client.get(url)
            response.raise_for_status()
            root = ET.fromstring(response.content)
    except Exception as exc:  # noqa: BLE001 - wrap upstream failures
        raise PaperSearchError(f"arXiv 搜索失败: {exc}") from exc
    normalized = [normalize_arxiv_entry(entry) for entry in root.findall(f"{_ATOM}entry")]
    return [item for item in normalized if item]


async def search_papers(query: str, limit: int = 10) -> list[dict]:
    """Search OpenAlex, falling back to arXiv when OpenAlex fails or is empty."""
    text = _clean_text(query, 200)
    if len(text) < 2:
        return []
    candidates: list[dict] = []
    try:
        candidates = await _search_openalex(text, limit)
    except PaperSearchError:
        candidates = []
    if not candidates:
        try:
            candidates = await _search_arxiv(text, limit)
        except PaperSearchError:
            if not candidates:
                raise
    return _dedupe(candidates, limit)


async def download_paper_pdf(pdf_url: str, *, max_bytes: int) -> bytes:
    """Download a public PDF with DNS pinning, bounded redirects and size cap."""
    try:
        url = validate_public_web_url(pdf_url)
    except ValueError as exc:
        raise PaperFetchError(f"论文链接不可用: {exc}") from exc
    if urlsplit(url).hostname in ("export.arxiv.org", "arxiv.org"):
        url = url.replace("http://", "https://", 1)
    client = create_public_web_client(timeout=40)
    try:
        for _ in range(MAX_REDIRECTS + 1):
            async with client.stream("GET", url, headers={"Accept": "application/pdf"}) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("location")
                    if not location:
                        raise PaperFetchError("论文下载重定向缺少目标地址")
                    try:
                        url = validate_public_web_url(urljoin(url, location))
                    except ValueError as exc:
                        raise PaperFetchError(f"论文下载重定向被拒绝: {exc}") from exc
                    continue
                if response.status_code != 200:
                    raise PaperFetchError(f"论文下载失败 (HTTP {response.status_code})")
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes(65536):
                    total += len(chunk)
                    if total > max_bytes:
                        raise PaperFetchError("论文 PDF 体积超过上限")
                    chunks.append(chunk)
                data = b"".join(chunks)
                if not data.startswith(b"%PDF-"):
                    raise PaperFetchError("下载内容不是有效的 PDF 文件")
                return data
        raise PaperFetchError("论文下载重定向次数过多")
    except PaperFetchError:
        raise
    except Exception as exc:  # noqa: BLE001 - wrap network failures
        raise PaperFetchError(f"论文下载失败: {exc}") from exc
    finally:
        await client.aclose()
