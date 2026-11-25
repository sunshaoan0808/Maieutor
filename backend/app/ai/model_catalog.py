"""Conservative defaults for verified model families; unknown relays remain unknown."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class CatalogEntry:
    pattern: str
    context_window: int
    max_output: int
    prompt_cache: str = 'auto'
    thinking: bool = False


# Keep rules narrow: model IDs and limits vary across relay vendors.
# Sources: official Claude model overview and OpenAI GPT-5 model docs.
CATALOG = (
    # https://platform.claude.com/docs/en/build-with-claude/context-windows
    CatalogEntry(r'(?i)(?:^|[/])claude-(?:fable|mythos|opus|sonnet|haiku)-5(?:[.-]\d+)*(?:$|[-.])', 1_000_000, 128_000, 'anthropic', True),
    CatalogEntry(r'(?i)(?:^|[/])claude-(?:opus|sonnet)-4[.-](?:6|7|8)(?:[.-]|$)', 1_000_000, 128_000, 'anthropic', True),
    CatalogEntry(r'(?i)(?:^|[/])claude-(?:opus|sonnet)-4[.-]5(?:[.-]|$)', 200_000, 64_000, 'anthropic', True),
    CatalogEntry(r'(?i)(?:^|[/])claude-haiku-4[.-]5(?:[.-]|$)', 200_000, 64_000, 'anthropic', True),
    # https://platform.openai.com/docs/models/gpt-5
    CatalogEntry(r'(?i)(?:^|[/])gpt-5(?:[.-]|$)', 400_000, 128_000, 'auto', True),
    # Older Anthropic generations have smaller default output ceilings.
    # https://platform.claude.com/docs/en/about-claude/models/overview
    CatalogEntry(r'(?i)(?:^|[/])claude-(?:sonnet|opus)-4(?:[-.]0)?(?:[-.]|$)', 200_000, 64_000, 'anthropic', True),
    CatalogEntry(r'(?i)(?:^|[/])claude-opus-4[-.]1(?:[-.]|$)', 200_000, 32_000, 'anthropic', True),
    # Legacy Claude 3.7 Sonnet had a 64k default output limit (retired on
    # Claude's own API in Feb 2026; some third-party relays still expose it).
    CatalogEntry(r'(?i)(?:^|[/])claude-3[-.]7[-.]sonnet(?:[-.]|$)', 200_000, 64_000, 'anthropic', True),
    CatalogEntry(r'(?i)(?:^|[/])claude-(?:3|3[.-]5)[-.](?:opus|sonnet|haiku)(?:[-.]|$)', 200_000, 8_192, 'anthropic', True),
    # https://platform.openai.com/docs/models/gpt-4o
    # https://platform.openai.com/docs/models/gpt-4.1
    CatalogEntry(r'(?i)(?:^|[/])gpt-4o(?:[-.]|$)', 128_000, 16_384),
    CatalogEntry(r'(?i)(?:^|[/])gpt-4[.-]1(?:[-.]|$)', 1_047_576, 32_768),
    CatalogEntry(r'(?i)(?:^|[/])(?:o1|o3|o4-mini)(?:[-.]|$)', 200_000, 100_000, 'auto', True),
    # Legacy DeepSeek IDs (the official DeepSeek V4 API uses newer IDs/limits).
    # https://api-docs.deepseek.com/quick_start/pricing
    CatalogEntry(r'(?i)(?:^|[/])deepseek-(?:chat|reasoner)(?:[-.]|$)', 64_000, 8_192, 'auto', True),
    CatalogEntry(r'(?i)(?:^|[/])deepseek-v3(?:[.-]|$)', 128_000, 8_192, 'auto', True),
    # https://help.aliyun.com/zh/model-studio/qwen-plus
    # https://help.aliyun.com/zh/model-studio/qwen-max
    CatalogEntry(r'(?i)(?:^|[/])qwen-plus(?:[-.]|$)', 1_000_000, 32_768, 'auto', True),
    CatalogEntry(r'(?i)(?:^|[/])qwen-max(?:[-.]|$)', 32_768, 8_192),
    CatalogEntry(r'(?i)(?:^|[/])qwen-turbo(?:[-.]|$)', 131_072, 8_192),
    # https://ai.google.dev/gemini-api/docs/models
    CatalogEntry(r'(?i)(?:^|[/])gemini-2[.-]0(?:[-.]|$)', 1_048_576, 8_192),
    CatalogEntry(r'(?i)(?:^|[/])gemini-2[.-]5(?:[-.]|$)', 1_048_576, 65_536, 'auto', True),
    CatalogEntry(r'(?i)(?:^|[/])gemini-3(?:[.-]|$)', 1_048_576, 65_536, 'auto', True),
    # Narrow conservative ceilings for relay-exposed Kimi/GLM/Grok families.
    # Endpoint observations override these estimates; no wildcard model match.
    CatalogEntry(r'(?i)(?:^|[/])kimi-k2(?:[-.]|$)', 131_072, 16_384, 'auto', True),
    CatalogEntry(r'(?i)(?:^|[/])moonshot-v1-8k(?:[-.]|$)', 8_192, 4_096),
    CatalogEntry(r'(?i)(?:^|[/])moonshot-v1-32k(?:[-.]|$)', 32_768, 8_192),
    CatalogEntry(r'(?i)(?:^|[/])glm-4[.-]5(?:[-.]|$)', 128_000, 8_192, 'auto', True),
    CatalogEntry(r'(?i)(?:^|[/])grok-3(?:[-.]|$)', 131_072, 16_384),
    CatalogEntry(r'(?i)(?:^|[/])grok-4(?:[-.]|$)', 256_000, 16_384, 'auto', True),
)


def lookup_model(model: str) -> CatalogEntry | None:
    for entry in CATALOG:
        if re.search(entry.pattern, model.strip()):
            return entry
    return None


def parse_vendor_capabilities(items: list[dict]) -> dict[str, dict[str, int]]:
    """Extract model-size observations explicitly supplied by /models.

    The vendor/relay response remains advisory and never overrides a user
    preference except for the hard known upper bound during budgeting.
    """
    parsed: dict[str, dict[str, int]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get('id') or item.get('name') or '').strip()
        if not model_id:
            continue
        provider = item.get('top_provider') or {}
        if not isinstance(provider, dict):
            provider = {}
        observed = {}
        for key, candidates in (
            ('context_window', (item.get('context_length'), item.get('context_window'),
                                item.get('input_token_limit'), provider.get('context_length'))),
            ('max_output', (item.get('max_output_tokens'), item.get('output_token_limit'),
                            provider.get('max_completion_tokens'))),
        ):
            for value in candidates:
                if isinstance(value, int) and not isinstance(value, bool) and 512 <= value <= 2_000_000:
                    observed[key] = value
                    break
        if observed:
            parsed[model_id] = observed
    return parsed
