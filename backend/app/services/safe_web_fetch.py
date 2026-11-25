"""Safe public-web text fetcher: all environments, no internal addresses."""
from __future__ import annotations

from html.parser import HTMLParser
from urllib.parse import urljoin

from app.utils.outbound_transport import create_public_web_client
from app.utils.outbound_url import validate_public_web_url

MAX_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 3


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
