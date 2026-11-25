"""Safe provider identification for user-supplied API credentials.

Never transmit an unknown key to unrelated vendors automatically.
"""
from __future__ import annotations
from dataclasses import dataclass
from app.ai.protocols import CHAT_COMPLETIONS, RESPONSES, MESSAGES
from app.ai.recommended_models import recommended_in_catalog


@dataclass(frozen=True)
class Candidate:
    name: str
    display_name: str
    protocol: str
    base_url: str


KNOWN = {
    'claude': Candidate('claude', 'Anthropic', MESSAGES, 'https://api.anthropic.com'),
    'openrouter': Candidate('openrouter', 'OpenRouter', CHAT_COMPLETIONS, 'https://openrouter.ai/api/v1'),
    'openai': Candidate('openai', 'OpenAI', RESPONSES, 'https://api.openai.com/v1'),
    'groq': Candidate('groq', 'Groq', CHAT_COMPLETIONS, 'https://api.groq.com/openai/v1'),
    'xai': Candidate('xai', 'xAI', CHAT_COMPLETIONS, 'https://api.x.ai/v1'),
    'gemini': Candidate('gemini', 'Google Gemini', CHAT_COMPLETIONS,
                        'https://generativelanguage.googleapis.com/v1beta/openai'),
    'deepseek': Candidate('deepseek', 'DeepSeek', CHAT_COMPLETIONS, 'https://api.deepseek.com/v1'),
    'qwen': Candidate('qwen', '通义千问', CHAT_COMPLETIONS,
                      'https://dashscope.aliyuncs.com/compatible-mode/v1'),
}


def detect_candidate(api_key: str, *, base_url: str = '', provider_hint: str = '') -> Candidate | None:
    key = api_key.strip()
    if provider_hint and provider_hint in KNOWN:
        original = KNOWN[provider_hint]
        return Candidate(original.name, original.display_name, original.protocol,
                         base_url or original.base_url)
    if base_url:
        return Candidate('custom', '自定义中转站', CHAT_COMPLETIONS, base_url)
    prefixes = (
        ('sk-ant-', 'claude'), ('sk-or-', 'openrouter'), ('sk-proj-', 'openai'),
        ('AIza', 'gemini'), ('gsk_', 'groq'), ('xai-', 'xai'),
    )
    for prefix, name in prefixes:
        if key.startswith(prefix):
            return KNOWN[name]
    # Any other sk- can belong to many unrelated vendors. Asking for the
    # vendor avoids accidentally exfiltrating credentials to foreign endpoints.
    return None


def choose_chat_model(models: list[str], requested: str = '') -> str:
    if requested:
        return requested.strip()
    candidates = [m for m in models if not any(
        term in m.lower() for term in ('embedding', 'embed-', 'tts', 'whisper', 'image',
                                      'dall-e', 'moderation', 'rerank', 'vision-only', 'realtime',
                                      'transcription', 'audio-'))]
    preferred = recommended_in_catalog(candidates)
    return (preferred or candidates or [''])[0]
