"""Safe public-web text fetcher: all environments, no internal addresses."""
from __future__ import annotations

from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit

import httpx

from app.services.web_search_providers import extract_public_url_keyless
from app.utils.outbound_transport import create_public_web_client
from app.utils.outbound_url import validate_public_web_url

MAX_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 3
MAX_CLIP_CHARS = 120_000
_FALLBACK_HTTP_STATUSES = (401, 403, 429, 500, 502, 503, 504)
_SPA_MARKERS = (
    '__next_data__',
    'id="root"',
    "id='root'",
    'id="app"',
    "id='app'",
    'id="__next"',
    "id='__next'",
    'enable javascript',
)


def _looks_like_spa_shell(raw_html: str, extracted_text: str) -> bool:
    text_len = len((extracted_text or '').strip())
    if text_len < 200 and len(raw_html or '') > 1500:
        return True
    if text_len < 250 and raw_html:
        lower = raw_html.lower()
        if any(marker in lower for marker in _SPA_MARKERS):
            return True
    return False


def _markdown_to_plain_text(md: str) -> str:
    text = (md or '').replace('\r\n', '\n')
    text = re.sub(r'!\[([^\]]*)\]\([^)]*\)', r'\1', text)
    text = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', text)
    text = re.sub(r'(?m)^```[^\n]*$', '', text)
    text = text.replace('`', '')
    text = re.sub(r'(?m)^#{1,6}\s+', '', text)
    text = re.sub(r'(?m)^>\s?', '', text)
    text = re.sub(r'(?m)^\s*[-*_]{3,}\s*$', '', text)
    text = re.sub(r'(?m)^\s*[-*+]\s+', '', text)
    text = re.sub(r'\*\*([^*]+)\*\*', r'\1', text)
    text = re.sub(r'__([^_]+)__', r'\1', text)
    text = re.sub(r'~~([^~]+)~~', r'\1', text)
    text = re.sub(r'(?<!\*)\*([^*\n]+)\*(?!\*)', r'\1', text)
    return ' '.join(text.split())


async def _fallback_keyless_extract(url: str) -> dict | None:
    safe_url = validate_public_web_url(url)
    return await extract_public_url_keyless(safe_url)


def _format_fallback_text_result(extracted: dict, fallback_url: str) -> dict | None:
    raw_md = str(extracted.get('markdown') or '').strip()
    plain = _markdown_to_plain_text(raw_md)
    if not plain:
        return None
    return {
        'url': str(extracted.get('url') or fallback_url),
        'title': ' '.join(str(extracted.get('title') or '').split()).strip()[:180],
        'content': plain[:12000],
        'truncated': len(plain) > 12000,
        'bytes_read': len(raw_md.encode('utf-8')),
        'extractor': str(extracted.get('extractor') or 'keyless'),
    }


def _format_fallback_markdown_result(extracted: dict, fallback_url: str) -> dict | None:
    raw_md = str(extracted.get('markdown') or '').strip()
    if not raw_md:
        return None
    final_url = str(extracted.get('url') or fallback_url)
    host_fallback = urlsplit(final_url).hostname or 'web-article'
    title = ' '.join(str(extracted.get('title') or '').split()).strip()[:180] or host_fallback
    truncated = len(raw_md) > MAX_CLIP_CHARS
    body = raw_md[:MAX_CLIP_CHARS]
    markdown = f"# {title}\n\n> 来源网址：{final_url}\n\n{body}\n"
    return {
        'url': final_url,
        'title': title,
        'markdown': markdown,
        'truncated': truncated,
        'bytes_read': len(raw_md.encode('utf-8')),
        'extractor': str(extracted.get('extractor') or 'keyless'),
    }


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.suppressed = 0
        self._in_title = False
        self._title_parts: list[str] = []
        self.blocks: list[str] = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == 'title':
            self._in_title = True
        if t in ('script', 'style', 'noscript', 'svg', 'template'):
            self.suppressed += 1
        if t in ('p', 'br', 'div', 'h1', 'h2', 'h3', 'li', 'article'):
            self.blocks.append('\n')

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == 'title':
            self._in_title = False
        if t in ('script', 'style', 'noscript', 'svg', 'template') and self.suppressed:
            self.suppressed -= 1

    def handle_data(self, data):
        if self._in_title:
            self._title_parts.append(data)
        if not self.suppressed:
            self.blocks.append(data)

    @property
    def title(self) -> str:
        return ' '.join(''.join(self._title_parts).split()).strip()[:180]


async def fetch_public_url_text(url: str) -> dict:
    current = validate_public_web_url(url)
    fallback_error: Exception | None = None
    direct_result: dict | None = None
    try:
        async with create_public_web_client(timeout=20.0) as client:
            for redirect in range(MAX_REDIRECTS + 1):
                # Connect-time DNS pinning prevents DNS rebinding; never use proxies.
                validate_public_web_url(current)
                async with client.stream('GET', current) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        if redirect == MAX_REDIRECTS:
                            raise ValueError('网页跳转次数过多')
                        location = response.headers.get('location')
                        if not location:
                            raise ValueError('网页重定向地址无效')
                        current = validate_public_web_url(urljoin(current, location))
                        continue
                    response.raise_for_status()
                    content_type = response.headers.get('content-type', '').lower()
                    if 'application/pdf' in content_type:
                        fallback_error = ValueError('只支持网页或纯文本，拒绝下载二进制文件')
                        break
                    if not any(item in content_type for item in ('text/html', 'text/plain',
                                                                  'application/xhtml+xml')):
                        raise ValueError('只支持网页或纯文本，拒绝下载二进制文件')
                    collected = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(collected) + len(chunk) > MAX_BYTES:
                            raise ValueError('网页正文超过2MB')
                        collected.extend(chunk)
                    encoding = response.encoding or 'utf-8'
                    try:
                        raw_html = collected.decode(encoding, errors='replace')
                    except LookupError:
                        raw_html = collected.decode('utf-8', errors='replace')
                    title = ''
                    is_html = 'html' in content_type
                    if is_html:
                        extractor = _TextExtractor()
                        extractor.feed(raw_html)
                        raw_text = ''.join(extractor.blocks)
                        title = extractor.title
                    else:
                        raw_text = raw_html
                    text = ' '.join(raw_text.split())
                    direct_result = {
                        'url': current,
                        'title': title,
                        'content': text[:12000],
                        'truncated': len(text) > 12000,
                        'bytes_read': len(collected),
                        'extractor': 'direct',
                    }
                    if is_html and _looks_like_spa_shell(raw_html, text):
                        break
                    return direct_result
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code not in _FALLBACK_HTTP_STATUSES:
            raise
        fallback_error = exc
    except (httpx.TimeoutException, httpx.ConnectError) as exc:
        fallback_error = exc

    if fallback_error is not None or direct_result is not None:
        extracted = await _fallback_keyless_extract(current)
        if extracted:
            formatted = _format_fallback_text_result(extracted, current)
            if formatted is not None:
                return formatted
        if direct_result is not None:
            return direct_result
        if fallback_error is not None:
            raise fallback_error
    raise ValueError('网页读取失败')


_IMG_URL_ATTRS = ('data-src', 'data-original', 'data-actualsrc', 'data-lazy-src', 'src')
_PX_DIM_RE = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*(?:px)?\s*$', re.IGNORECASE)
_DISALLOWED_IMG_SCHEMES = ('data:', 'javascript:', 'vbscript:', 'blob:', 'about:', 'file:', '#')


def _parse_px_dimension(value: str | None) -> float | None:
    if not value:
        return None
    match = _PX_DIM_RE.match(value)
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def _is_tracking_pixel_attrs(attr_map: dict[str, str]) -> bool:
    width = _parse_px_dimension(attr_map.get('width'))
    height = _parse_px_dimension(attr_map.get('height'))
    if width is not None and width <= 2:
        return True
    if height is not None and height <= 2:
        return True
    return False


def _first_srcset_url(srcset: str) -> str:
    text = (srcset or '').strip()
    if not text:
        return ''
    first_token = text.split()[0].rstrip(',')
    if ',' in first_token:
        parts = re.split(r',(?=(?:https?://|//|/))', first_token, maxsplit=1)
        first_token = parts[0].strip()
    return first_token.strip()


def _clean_markdown_image_alt(raw_alt: str | None) -> str:
    cleaned = re.sub(r'\s+', ' ', str(raw_alt or '')).strip()
    cleaned = cleaned.replace('[', '(').replace(']', ')')
    cleaned = cleaned[:120].strip()
    return cleaned or '图片'


def _extract_img_url_and_alt(attr_map: dict[str, str], base_url: str = '') -> tuple[str | None, str]:
    if _is_tracking_pixel_attrs(attr_map):
        return None, ''
    candidates: list[str] = []
    for key in _IMG_URL_ATTRS:
        val = attr_map.get(key)
        if val:
            candidates.append(val)
    for key in ('data-srcset', 'srcset'):
        srcset = attr_map.get(key)
        if srcset:
            first = _first_srcset_url(srcset)
            if first:
                candidates.append(first)

    for raw in candidates:
        cand = raw.strip()
        if not cand:
            continue
        lowered = cand.lower()
        if lowered.startswith(_DISALLOWED_IMG_SCHEMES):
            continue
        if base_url:
            resolved = urljoin(base_url, cand)
        elif cand.startswith('//'):
            resolved = f'https:{cand}'
        else:
            resolved = cand
        scheme = urlsplit(resolved).scheme.lower()
        if scheme and scheme not in ('http', 'https'):
            continue
        safe_url = (
            resolved.replace(' ', '%20')
            .replace('\t', '%09')
            .replace('(', '%28')
            .replace(')', '%29')
        )
        alt = _clean_markdown_image_alt(attr_map.get('alt') or attr_map.get('title'))
        return safe_url, alt
    return None, ''


class _MarkdownClipper(HTMLParser):
    """Extract clean article Markdown and page title from public HTML."""

    _SKIP_TAGS = {'script', 'style', 'noscript', 'svg', 'template', 'iframe', 'nav', 'footer', 'aside', 'form'}

    def __init__(self, base_url: str = '') -> None:
        super().__init__(convert_charrefs=True)
        self._base_url = (base_url or '').strip()
        self._skip = 0
        self._in_title = False
        self._in_pre = False
        self._in_code = False
        self._title_parts: list[str] = []
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == 'title':
            self._in_title = True
            return
        if t in self._SKIP_TAGS:
            self._skip += 1
            return
        if self._skip:
            return
        if t in ('h1', 'h2', 'h3', 'h4'):
            self._parts.append('\n\n' + '#' * int(t[1]) + ' ')
        elif t == 'pre':
            self._in_pre = True
            self._parts.append('\n\n```\n')
        elif t == 'code' and not self._in_pre:
            self._in_code = True
            self._parts.append('`')
        elif t == 'blockquote':
            self._parts.append('\n\n> ')
        elif t == 'li':
            self._parts.append('\n- ')
        elif t in ('p', 'div', 'section', 'article', 'tr'):
            self._parts.append('\n\n')
        elif t == 'br':
            self._parts.append('\n')
        elif t in ('td', 'th'):
            self._parts.append(' | ')
        elif t == 'img':
            attr_map = {k.lower(): (v or '').strip() for k, v in attrs if k}
            img_url, img_alt = _extract_img_url_and_alt(attr_map, base_url=self._base_url)
            if img_url:
                self._parts.append(f'\n\n![{img_alt}]({img_url})\n\n')

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == 'title':
            self._in_title = False
            return
        if t in self._SKIP_TAGS and self._skip:
            self._skip -= 1
            return
        if self._skip:
            return
        if t == 'pre' and self._in_pre:
            self._in_pre = False
            self._parts.append('\n```\n\n')
        elif t == 'code' and self._in_code:
            self._in_code = False
            self._parts.append('`')
        elif t in ('h1', 'h2', 'h3', 'h4', 'p'):
            self._parts.append('\n')

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
            return
        if self._skip or not data:
            return
        if self._in_pre:
            self._parts.append(data)
        else:
            collapsed = re.sub(r'[ \t\r\n]+', ' ', data)
            self._parts.append(collapsed)

    @property
    def title(self) -> str:
        return ' '.join(''.join(self._title_parts).split()).strip()[:180]

    def render(self) -> str:
        raw = ''.join(self._parts)
        raw = re.sub(r'[ \t]+\n', '\n', raw)
        raw = re.sub(r'\n{3,}', '\n\n', raw)
        return raw.strip()


async def fetch_public_url_markdown(url: str) -> dict:
    """Safely fetch a public webpage/plain-text URL and clip it to Markdown."""
    current = validate_public_web_url(url)
    fallback_error: Exception | None = None
    direct_result: dict | None = None
    try:
        async with create_public_web_client(timeout=20.0) as client:
            for redirect in range(MAX_REDIRECTS + 1):
                validate_public_web_url(current)
                async with client.stream('GET', current) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        if redirect == MAX_REDIRECTS:
                            raise ValueError('网页跳转次数过多')
                        location = response.headers.get('location')
                        if not location:
                            raise ValueError('网页重定向地址无效')
                        current = validate_public_web_url(urljoin(current, location))
                        continue
                    response.raise_for_status()
                    content_type = response.headers.get('content-type', '').lower()
                    if 'application/pdf' in content_type:
                        fallback_error = ValueError('只支持网页或文本链接，拒绝下载二进制文件')
                        break
                    if not any(item in content_type for item in (
                        'text/html', 'text/plain', 'text/markdown', 'application/xhtml+xml',
                    )):
                        raise ValueError('只支持网页或文本链接，拒绝下载二进制文件')
                    collected = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(collected) + len(chunk) > MAX_BYTES:
                            raise ValueError('网页正文超过 2MB 上限')
                        collected.extend(chunk)
                    encoding = response.encoding or 'utf-8'
                    try:
                        raw_html = collected.decode(encoding, errors='replace')
                    except LookupError:
                        raw_html = collected.decode('utf-8', errors='replace')

                    host_fallback = urlsplit(current).hostname or 'web-article'
                    is_html = 'html' in content_type or 'xhtml' in content_type
                    if is_html:
                        clipper = _MarkdownClipper(base_url=current)
                        clipper.feed(raw_html)
                        title = clipper.title or host_fallback
                        body = clipper.render()
                    else:
                        title = host_fallback
                        body = raw_html.strip()

                    if not body:
                        fallback_error = ValueError('未能从该网页提取到有效正文内容')
                        break
                    truncated = len(body) > MAX_CLIP_CHARS
                    clipped_body = body[:MAX_CLIP_CHARS]
                    markdown = f"# {title}\n\n> 来源网址：{current}\n\n{clipped_body}\n"
                    direct_result = {
                        'url': current,
                        'title': title,
                        'markdown': markdown,
                        'truncated': truncated,
                        'bytes_read': len(collected),
                        'extractor': 'direct',
                    }
                    if is_html and _looks_like_spa_shell(raw_html, body):
                        break
                    return direct_result
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code not in _FALLBACK_HTTP_STATUSES:
            raise
        fallback_error = exc
    except (httpx.TimeoutException, httpx.ConnectError) as exc:
        fallback_error = exc

    if fallback_error is not None or direct_result is not None:
        extracted = await _fallback_keyless_extract(current)
        if extracted:
            formatted = _format_fallback_markdown_result(extracted, current)
            if formatted is not None:
                return formatted
        if direct_result is not None:
            return direct_result
        if fallback_error is not None:
            raise fallback_error
    raise ValueError('网页读取失败')
