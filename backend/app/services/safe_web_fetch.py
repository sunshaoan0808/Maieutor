"""Safe public-web text fetcher: all environments, no internal addresses."""
from __future__ import annotations

from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit

from app.utils.outbound_transport import create_public_web_client
from app.utils.outbound_url import validate_public_web_url

MAX_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 3
MAX_CLIP_CHARS = 120_000


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.suppressed = 0
        self.blocks: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'noscript', 'svg', 'template'):
            self.suppressed += 1
        if tag in ('p', 'br', 'div', 'h1', 'h2', 'h3', 'li', 'article'):
            self.blocks.append('\n')

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'noscript', 'svg', 'template') and self.suppressed:
            self.suppressed -= 1

    def handle_data(self, data):
        if not self.suppressed:
            self.blocks.append(data)


async def fetch_public_url_text(url: str) -> dict:
    current = validate_public_web_url(url)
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
                    raw = collected.decode(encoding, errors='replace')
                except LookupError:
                    raw = collected.decode('utf-8', errors='replace')
                if 'html' in content_type:
                    extractor = _TextExtractor()
                    extractor.feed(raw)
                    raw = ''.join(extractor.blocks)
                text = ' '.join(raw.split())
                return {'url': current, 'content': text[:12000],
                        'truncated': len(text) > 12000,
                        'bytes_read': len(collected)}
    raise ValueError('网页读取失败')


class _MarkdownClipper(HTMLParser):
    """Extract clean article Markdown and page title from public HTML."""

    _SKIP_TAGS = {'script', 'style', 'noscript', 'svg', 'template', 'iframe', 'nav', 'footer', 'aside', 'form'}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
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
                    raw = collected.decode(encoding, errors='replace')
                except LookupError:
                    raw = collected.decode('utf-8', errors='replace')

                host_fallback = urlsplit(current).hostname or 'web-article'
                if 'html' in content_type or 'xhtml' in content_type:
                    clipper = _MarkdownClipper()
                    clipper.feed(raw)
                    title = clipper.title or host_fallback
                    body = clipper.render()
                else:
                    title = host_fallback
                    body = raw.strip()

                if not body:
                    raise ValueError('未能从该网页提取到有效正文内容')
                truncated = len(body) > MAX_CLIP_CHARS
                body = body[:MAX_CLIP_CHARS]
                markdown = f"# {title}\n\n> 来源网址：{current}\n\n{body}\n"
                return {
                    'url': current,
                    'title': title,
                    'markdown': markdown,
                    'truncated': truncated,
                    'bytes_read': len(collected),
                }
    raise ValueError('网页读取失败')
